"""Langfuse 셀프호스팅용 .env를 무작위 비밀값으로 만들고, 앱(.env)에 넣을 API 키를 출력한다.

실행: python deploy/langfuse/make_env.py   (이미 .env가 있으면 덮어쓰지 않는다)
"""
import secrets
from pathlib import Path

HERE = Path(__file__).parent


def main() -> None:
    out = HERE / ".env"
    if out.exists():
        raise SystemExit(f"{out}가 이미 있습니다. 새로 만들려면 지우고 다시 실행하세요 (기존 데이터의 암호화 키가 바뀝니다).")
    pg = secrets.token_hex(16)
    minio = secrets.token_hex(16)
    values = {
        "NEXTAUTH_SECRET": secrets.token_hex(32),
        "SALT": secrets.token_hex(16),
        "ENCRYPTION_KEY": secrets.token_hex(32),  # 64자리 hex 필수
        "POSTGRES_PASSWORD": pg,
        "DATABASE_URL": f"postgresql://postgres:{pg}@postgres:5432/postgres",
        "CLICKHOUSE_PASSWORD": secrets.token_hex(16),
        "REDIS_AUTH": secrets.token_hex(16),
        "MINIO_ROOT_PASSWORD": minio,
        "LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY": minio,
        "LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY": minio,
        "LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY": minio,
        "LANGFUSE_INIT_PROJECT_PUBLIC_KEY": "pk-lf-" + secrets.token_hex(16),
        "LANGFUSE_INIT_PROJECT_SECRET_KEY": "sk-lf-" + secrets.token_hex(16),
        "LANGFUSE_INIT_USER_PASSWORD": secrets.token_urlsafe(18),
    }
    lines = []
    for line in (HERE / ".env.example").read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={values[key]}" if key in values else line)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out.chmod(0o600)
    print(f"만듦: {out} (권한 600)")
    print("앱 .env에 넣을 값:")
    print(f"  LANGFUSE_PUBLIC_KEY={values['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}")
    print("  LANGFUSE_SECRET_KEY=(deploy/langfuse/.env의 LANGFUSE_INIT_PROJECT_SECRET_KEY)")
    print("  LANGFUSE_HOST=http://localhost:3000")


if __name__ == "__main__":
    main()
