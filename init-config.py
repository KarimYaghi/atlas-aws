"""Create a private configuration once. Never print generated values."""
import os
from pathlib import Path
from secrets import token_hex

root = Path(__file__).resolve().parent
db_password = token_hex(32)
lines = []
for line in (root / ".env.example").read_text().splitlines():
    key = line.partition("=")[0]
    if key in {"ATLAS_EXTERNAL_ID", "ATLAS_API_TOKEN", "ATLAS_ENABLEMENT_EXTERNAL_ID"}:
        line = key + "=" + token_hex(32)
    elif key == "POSTGRES_PASSWORD":
        line = key + "=" + db_password
    elif key == "ATLAS_DATABASE_URL":
        line = line.replace("replace-db-password", db_password)
    lines.append(line)
with os.fdopen(os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
    stream.write("\n".join(lines) + "\n")
print("Created .env. Keep it private and retain it with your database volume.")
