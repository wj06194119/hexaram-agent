"""仅在本机终端录入 DeepSeek 密钥，不发送请求。"""

import getpass
import os
import sys
import warnings
from pathlib import Path

from dotenv import dotenv_values, set_key

from src.config import ROOT, load_settings


def configure(path: Path) -> bool:
    cfg = load_settings(path)
    local = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    if (not cfg.enable_vision or not cfg.deepseek_vision
            or any(k in os.environ for k in ("LLM_API_KEY", "LLM_BASE_URL", "VISION_MODEL", "ENABLE_VISION"))):
        print("请先核对本地 .env 的 DeepSeek 配置及同名环境变量，未修改密钥。")
        return False
    if local.get("LLM_API_KEY") and input("已有本地密钥。要替换它吗？输入 YES 继续。") != "YES":
        return False
    print("仅写入本机项目的 .env，密钥以明文保存。请勿分享该文件。")
    print("服务地址为 https://api.deepseek.com，视觉模型为 deepseek-flash。")
    with warnings.catch_warnings():
        # 无法隐藏输入时停止，避免回退到可见的密码输入。
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("请粘贴 DeepSeek API Key 后按回车（输入不可见）\n").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key or "${" in key:
        print("密钥为空或包含无效字符，未保存。")
        return False
    set_key(str(path), "LLM_API_KEY", key)
    print("已保存。回到「截图识别」，点击「重新检查本地配置」或刷新页面。尚未请求模型。")
    return True


if __name__ == "__main__":
    try:
        if not sys.stdin.isatty():
            print("请在本机交互终端运行。")
            sys.exit(1)
        sys.exit(0 if configure(ROOT / ".env") else 1)
    except (EOFError, KeyboardInterrupt, OSError, ValueError, getpass.GetPassWarning):
        print("录入已中止，请检查本地配置和终端。")
        sys.exit(1)
