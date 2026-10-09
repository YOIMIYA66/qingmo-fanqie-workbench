"""Windows double-click entry point; uses the repository's isolated Python."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description="启动本机番茄工作台")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--migrate-only", action="store_true", help="仅初始化/迁移数据库")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")
    root = Path(__file__).resolve().parents[1]
    if not (root / "backend" / "static" / "index.html").is_file():
        raise SystemExit("请先运行 scripts/setup-fanqie.ps1 构建界面")
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    os.environ["ONNX_EMBEDDING_MODEL_DIR"] = str(root / "backend" / "embedding" / "onnx")
    if not (root / "backend" / ".env").is_file():
        runpy.run_path(str(root / "scripts" / "configure_fanqie.py"))
    os.chdir(root / "backend")
    sys.path.insert(0, str(root / "backend"))
    from app.config import settings
    profile = "alembic-sqlite.ini" if settings.database_url.startswith("sqlite") else "alembic-postgres.ini"
    subprocess.run([sys.executable, "-m", "alembic", "-c", profile, "upgrade", "head"], check=True)
    if args.migrate_only:
        return
    print(f"\n打开 http://127.0.0.1:{args.port} ，登录后点击“新建番茄小说”。按 Ctrl+C 停止。\n", flush=True)
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
