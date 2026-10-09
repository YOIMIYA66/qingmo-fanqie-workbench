"""One-time local configuration. Never overwrites an existing .env."""
import getpass
import json
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
backend = root / "backend"
target = backend / ".env"
if target.exists():
    print("backend/.env 已存在，保持原配置。")
else:
    username = input("工作台登录用户名 [writer]: ").strip() or "writer"
    password = getpass.getpass("工作台登录密码（留空自动生成）: ")
    if not password:
        password = secrets.token_urlsafe(18)
        print(f"请保存你的工作台密码：{password}")
    if len(password) < 10:
        raise SystemExit("密码至少 10 位，请重新运行配置。")
    values = {
        "DATABASE_URL": f"sqlite+aiosqlite:///{(backend / 'data' / 'fanqie-local.db').as_posix()}",
        "LOCAL_AUTH_ENABLED": "true", "LOCAL_AUTH_USERNAME": username,
        "LOCAL_AUTH_PASSWORD": password, "LOCAL_AUTH_DISPLAY_NAME": "小说作者",
        "SESSION_SECRET_KEY": secrets.token_urlsafe(48),
        "SESSION_COOKIE_SECURE": "false",  # Local loopback HTTP only; server binds 127.0.0.1.
        "EMAIL_AUTH_ENABLED": "false", "EMAIL_REGISTER_ENABLED": "false",
        "APP_HOST": "127.0.0.1", "APP_PORT": "8000",
        "ONNX_EMBEDDING_MODEL_DIR": (backend / "embedding" / "onnx").as_posix(),
        "ONNX_EMBEDDING_OFFLINE": "false", "DEBUG": "false",
    }
    with target.open("x", encoding="utf-8") as f:
        for key, value in values.items():
            f.write(f"{key}={json.dumps(value, ensure_ascii=False)}\n")
    print("本机配置已保存。模型 API 与番茄登录请在网页中配置。")
