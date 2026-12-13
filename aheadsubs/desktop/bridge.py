"""JSON desktop control interface for the AheadSubs service."""
import argparse
import json
import shutil
import sqlite3
import sys
from contextlib import redirect_stdout

from ..adapters.potplayer import parse_hotkey
from ..user_errors import ServiceStateError, UserInputError
from ..inference import crisp
from ..inference.errors import ProviderError
from . import assets, credentials, hardware, runtime
from .assets import MODELS
from ..inference.chatgpt_auth import ChatGPTAccounts
from ..inference.dashscope import DASHSCOPE_ASR_MODELS
from ..inference.providers import MINIMAX_MODEL, QWEN_MT_MODELS, qwen_mt_credentials
from ..server.engine import TranslationSettings
from ..client import RelayClient, RelayHTTPError
from ..server.history import InspectionError, inspect_cache, inspection_subtitle


def status():
    settings = runtime.config()
    health = runtime.service_health()
    integrations = {player: assets.integration_status(player) for player in ("potplayer", "mpv")}
    try:
        accounts = ChatGPTAccounts().status()
    except (OSError, ValueError, sqlite3.Error):
        accounts = []
    return {"running": health is not None, "active_sessions": (health or {}).get("active_sessions"),
            "unavailable_shortcuts": (health or {}).get("unavailable_shortcuts", []),
            "settings": {key: settings[key] for key in runtime.DEFAULTS},
            "credentials": credentials.public_state(settings),
            "chatgpt_accounts": accounts, "minimax_model": MINIMAX_MODEL,
            "models": {model: assets.model_ready(label) for model, label in MODELS.items()},
            "active_models": sorted(assets.active_models(health)),
            "potplayer_detected": integrations["potplayer"]["detected"], "integrations": integrations,
            "ffmpeg_detected": bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))}


def check_requirements(item, endpoint=None):
    requested = set(item.split(",")) if item else set()
    if not requested <= {"vulkan", "cuda", "dashscope"}:
        raise UserInputError("unknown-settings", "未知的预设运行条件。")
    missing = []
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        missing.append("ffmpeg")
    if "vulkan" in requested and not hardware.vulkan_available():
        missing.append("vulkan")
    if "cuda" in requested and not hardware.cuda_available():
        missing.append("cuda")
    if "dashscope" in requested:
        settings = runtime.config()
        try:
            qwen_mt_credentials(settings["qwen_mt_url"] if endpoint is None else endpoint,
                                api_key=credentials.resolve(settings, "dashscope"))
        except ValueError:
            missing.append("dashscope")
    return {"missing": missing}


def validate_settings(updates):
    if not isinstance(updates, dict) or not updates.keys() <= (runtime.DEFAULTS.keys() | {"credentials"}):
        raise UserInputError("unknown-settings", "设置包含未知选项。")
    settings = runtime.config()
    for key, value in updates.items():
        if key == "credentials":
            credentials.update(settings, value)
            continue
        if key == "translation_enhancements":
            settings[key] = validate_enhancements(value)
            continue
        if isinstance(value, bool) and key in {"diagnostics", "pot_hotkey", "bilingual"}:
            value = "1" if value else "0"
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise UserInputError("invalid-setting", f"无效的设置项 {key}。", key)
        settings[key] = str(value).strip()
    for key, options in {
        "asr": {"local", "openai", "compatible", "qwen", "dashscope", *crisp.MODELS}, "qwen_size": {"0.6b", "1.7b"},
        "crisp_device": {"cpu", "vulkan"}, "cohere_mode": {"clean", "verbatim"},
        "mt": {"local", "openai", "compatible", "qwen-mt", "chatgpt", "minimax"}, "device": {"cpu", "cuda"},
        "asr_device": {"", "cpu", "cuda"}, "mt_device": {"", "cpu", "cuda"},
        "diagnostics": {"0", "1"}, "pot_hotkey": {"0", "1"}, "vad_model": {"silero", "fsmn"},
        "bilingual": {"0", "1"},
        "route": {"asr+mt", "OpenAI AST (English)"}, "qwen_mt_model": QWEN_MT_MODELS,
        "dashscope_asr_model": DASHSCOPE_ASR_MODELS,
    }.items():
        if settings[key] not in options:
            raise UserInputError("invalid-setting", f"不支持的设置值 {key}。", key)
    for key in runtime.DEFAULT_KEYS:
        try:
            parse_hotkey(settings[key])
        except ValueError as exc:
            raise UserInputError("invalid-setting", "无效的 PotPlayer 快捷键。", key) from exc
    if settings["pot_start_key"] == settings["pot_stop_key"]:
        raise UserInputError("invalid-setting", "开启和停止快捷键不能相同。", "pot_stop_key")
    if not settings["target"]:
        raise UserInputError("target-required", "请选择字幕目标语言。")
    try:
        numbers = {key: float(settings[key]) for key in (
            "chunk", "before", "after", "min_speech", "max_speech", "min_silence_ms", "pad_ms", "vad_threshold", "backfill")}
    except ValueError as exc:
        raise UserInputError("timeline-number", "高级时间轴设置需要填写数字。") from exc
    if not (4 <= numbers["chunk"] <= 20 and 0 <= numbers["before"] <= 5 and 0 <= numbers["after"] <= 5
            and 0.2 <= numbers["min_speech"] <= numbers["max_speech"] and 2 <= numbers["max_speech"] <= 20
            and 40 <= numbers["min_silence_ms"] <= 2000
            and 0 <= numbers["pad_ms"] <= 500 and 0 < numbers["vad_threshold"] < 1
            and 0 <= numbers["backfill"] <= 30):
        raise UserInputError("timeline-range", "高级时间轴设置超出支持范围。")
    for key in ("chunk", "min_silence_ms", "pad_ms"):
        if not numbers[key].is_integer():
            raise UserInputError("integer-setting", f"{key} 必须是整数。", key)
        settings[key] = str(int(numbers[key]))
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise UserInputError("ffmpeg", "未找到 FFmpeg 和 FFprobe。请使用 Windows 发布包，或为源码运行配置 PATH。")
    ast = settings["route"] == "OpenAI AST (English)"
    if ast or "openai" in (settings["asr"], settings["mt"]):
        credentials.resolve(settings, "openai")
    if not ast:
        if settings["asr"] in crisp.MODELS and settings["source"] not in crisp.languages(settings["asr"]):
            raise UserInputError("crisp-source", "请手动选择模型支持的视频语言。Parakeet 仅支持日语。")
        if settings["mt"] == "qwen-mt" or settings["asr"] == "dashscope":
            qwen_mt_credentials(settings["qwen_mt_url"], api_key=credentials.resolve(settings, "dashscope"))
        if settings["asr"] == "compatible":
            credentials.resolve(settings, "compatible-asr", settings["asr_url"])
        if settings["mt"] == "compatible":
            credentials.resolve(settings, "compatible-mt", settings["llm_url"])
        if settings["mt"] == "chatgpt":
            validate_chatgpt(settings["chatgpt_account"], settings["chatgpt_model"])
        if settings["mt"] == "minimax":
            credentials.resolve(settings, "minimax")
    return settings


def apply(updates, progress=None, *, include_status=True):
    runtime.DATA.mkdir(parents=True, exist_ok=True)
    with (runtime.DATA / "starting.lock").open("a+b") as startup:
        runtime.lock_service(startup, wait=True)
        settings = validate_settings(updates)
        runtime.save_config(settings)
        runtime.PAUSED.unlink(missing_ok=True)
        runtime.start_locked(True, apply_saved=True, progress=progress)
    return status() if include_status else {}


def validate_enhancements(values):
    if not isinstance(values, dict):
        raise UserInputError("bad-enhancements", "翻译增强设置格式无效。")
    for model, value in values.items():
        if not (model.partition(":")[0] in {"openai", "compatible", "qwen-mt", "chatgpt", "minimax"}
                and isinstance(value, dict)
                and value.keys() - {"context_chars"} == {"enabled", "previous_cues", "prompt"}
                and isinstance(value["enabled"], bool) and isinstance(value["prompt"], str)):
            raise UserInputError("bad-enhancements", "翻译增强设置格式无效。")
        TranslationSettings(value["previous_cues"], value["prompt"],
                            value.get("context_chars", TranslationSettings.context_chars))
    return values


def validate_chatgpt(account, model):
    profile = next((item for item in ChatGPTAccounts().status() if item["id"] == account), {})
    if not profile.get("connected"):
        raise UserInputError("chatgpt_sign_in_required", "请在云端配置中登录 ChatGPT 并授权使用订阅。")
    if not any(item["id"] == model for item in profile["models"]):
        raise UserInputError("account-model", "请在云端配置中选择此 ChatGPT 账号可用的模型。")


def run_command(command, item=None, folder=None):
    if command.startswith("chatgpt-"):
        accounts = ChatGPTAccounts()
        result = {}
        if command == "chatgpt-login":
            item = accounts.sign_in(item)
            result["selected"] = item
            if any(p["id"] == item and p["connected"] for p in accounts.status()):
                try:
                    accounts.models(item)
                except ValueError as exc:
                    result["notice"] = str(exc)
                    if isinstance(exc, (ProviderError, UserInputError)):
                        result["notice_code"] = exc.kind if isinstance(exc, ProviderError) else exc.code
        elif command == "chatgpt-models":
            accounts.models(item)
        elif command == "chatgpt-logout":
            result["revoked"] = accounts.sign_out(item)
        result["accounts"] = accounts.status()
        return result
    if command == "status":
        return status()
    if command == "cloud-usage":
        from ..inference.usage import USAGE_DB, read_usage

        return read_usage(runtime.DATA / "cache" / USAGE_DB)
    if command == "preset-check":
        raw = sys.stdin.read()
        return check_requirements(item, json.loads(raw)["qwen_mt_url"] if raw else None)
    if command == "automation":
        from ..automation_text import text
        from .automation import configure

        if item not in (None, "mcp-enable", "mcp-disable", "cli-install", "cli-remove"):
            raise ValueError(text("error.integration_action"))
        return configure(item)
    if command == "folder-tasks":
        from .folder_tasks import configure

        return configure(item, sys.stdin)
    if command in {"inspect", "inspect-library", "inspect-rows", "inspect-srt", "inspect-regenerate"}:
        cache = runtime.DATA / "cache" / "cache.sqlite3"
        if command == "inspect-regenerate":
            try:
                token = runtime.CONTROL.read_text(encoding="ascii")
                return RelayClient(runtime.PORT).send("inspection/regenerate", {"key": item, "token": token},
                                                      timeout=18)
            except RelayHTTPError as exc:
                raise InspectionError(exc.error_code or "inspection_service_required") from exc
            except OSError as exc:
                raise InspectionError("inspection_service_required") from exc
        if command == "inspect-srt":
            try:
                return inspection_subtitle(cache, item, json.load(sys.stdin).get("output"))
            except OSError as exc:
                raise InspectionError("inspection_write_failed") from exc
        return inspect_cache(cache, item, catalog_only=command == "inspect-library",
                             rows_only=command == "inspect-rows")
    if command == "install":
        if item not in MODELS:
            raise UserInputError("model-unsupported", "请选择已支持的本地模型。")
        if not assets.model_ready(MODELS[item]):
            assets.install_model(MODELS[item])
        return status()
    if command == "uninstall":
        if item not in MODELS:
            raise UserInputError("model-unsupported", "请选择已支持的本地模型。")
        assets.uninstall_model(item, MODELS[item])
        return status()
    if command == "apply":
        return apply(json.load(sys.stdin), lambda stage: print("apply:" + stage, file=sys.stderr, flush=True),
                     include_status=item != "refresh-in-ui")
    if command == "save-credentials":
        settings = runtime.config()
        credentials.update(settings, json.load(sys.stdin))
        runtime.save_config(settings)
        return {"credentials": credentials.public_state(settings)}
    if command == "stop":
        runtime.background_stop()
        return {"running": False}
    if command in {"pot-windows", "pot-start", "pot-stop"}:
        from ..adapters.potplayer import list_windows

        windows = list_windows()
        if command == "pot-windows":
            return {"windows": [{"id": hwnd, "title": title} for hwnd, title in windows]}
        if not item or not any(str(hwnd) == item for hwnd, _ in windows):
            raise UserInputError("window-closed", "该 PotPlayer 窗口已关闭。")
        switches = {"pot-start": "--pot-hwnd", "pot-stop": "--pot-stop-hwnd"}
        runtime.spawn([str(runtime.LAUNCHER), switches[command], item], runtime.DATA / "potplayer.log")
        return {}
    if command == "integrate":
        assets.configure_player(item, folder)
        return {"installed": item}
    if command == "unintegrate":
        assets.unconfigure_player(item)
        return {"removed": item}
    return {"logs": {"server": str(runtime.LOG), "player": str(runtime.DATA / "potplayer.log"),
                     "setup": str(runtime.DATA / "setup.log")}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("status", "cloud-usage", "preset-check", "automation", "folder-tasks", "install",
                                           "uninstall", "apply", "save-credentials", "stop",
                                           "integrate", "unintegrate", "logs", "inspect", "inspect-library",
                                           "inspect-rows", "inspect-srt", "inspect-regenerate",
                                           "pot-windows", "pot-start", "pot-stop", "chatgpt-status", "chatgpt-login",
                                           "chatgpt-models", "chatgpt-logout"))
    parser.add_argument("item", nargs="?")
    parser.add_argument("--folder")
    args = parser.parse_args()
    result = {"ok": True}
    try:
        with redirect_stdout(sys.stderr):
            result.update(run_command(args.command, args.item, args.folder))
    except InspectionError as exc:
        result = {"ok": False, "error": str(exc), "error_code": str(exc)}
    except UserInputError as exc:
        result = {"ok": False, "error": str(exc), "error_code": exc.code, "error_args": exc.display_args}
    except ProviderError as exc:
        result = {"ok": False, "error": str(exc), "error_code": exc.kind}
    except (ServiceStateError, assets.ModelRemovalError) as exc:
        result = {"ok": False, "error": str(exc), "error_code": exc.code}
    except (ValueError, RuntimeError) as exc:
        result = {"ok": False, "error": str(exc)}
    except Exception as exc:
        result = {"ok": False, "error_code": "backend-failed", "error": f"操作失败（{type(exc).__name__}）。请检查网络、文件和运行环境。"}
        if args.command in {"uninstall", "install"}:
            result["error_code"] = "uninstall-failed" if args.command == "uninstall" else "download-failed"
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
