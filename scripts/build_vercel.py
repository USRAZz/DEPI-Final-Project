"""Assemble the Vercel deployment in .vercel-build/ (screens + the five services in one function).

    cd frontend && npm run build && cd ..
    python scripts/build_vercel.py
    cd .vercel-build && vercel deploy --prod

Layout: public/ = frontend/dist, api/index.py = deploy/vercel/index.py, securefin/ = the repo's services, contracts,
ai_core, prompts and policies in their usual places (the services find prompts and policies by relative path).
"""
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".vercel-build"
SERVICES = ("api", "gateway", "risk", "agent", "extractor")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", ".pytest_cache", ".venv", "notebooks")

# pymupdf < 2: 2.x pulls onnxruntime, numpy and pymupdf4llm (~200 MB); the function then passes Vercel's bundle
# limit and installs its dependencies at every cold start (3 s + imports, ~7 s before the first answer)
REQUIREMENTS = """\
fastapi>=0.115
starlette>=0.40
httpx>=0.27
pydantic>=2.6
sqlalchemy>=2.0
psycopg[binary]>=3.1
PyJWT>=2.10
python-multipart>=0.0.9
pyyaml>=6.0
openai>=1.40
python-dotenv>=1.0
pymupdf>=1.24,<2
pillow>=10.0
"""

VERCEL = {
    # no framework preset ("Other"): newer Vercel CLIs detect FastAPI and would route every request to one app,
    # past public/ and the rewrites below
    "framework": None,
    # 300 s: reading an invoice image with a vision model, then extracting and categorizing it, can take 1-2 minutes
    "functions": {"api/index.py": {"maxDuration": 300, "includeFiles": "securefin/**"}},
    # the function must run next to the Neon database: every read is ~6 round trips, so another continent adds
    # ~100 ms each (a dashboard took 25 s). Our Neon is AWS us-east-1 -> iad1; a Frankfurt database -> VERCEL_REGION=fra1
    "regions": [os.environ.get("VERCEL_REGION", "iad1")],
    "rewrites": [
        {"source": "/api/:path*", "destination": "/api/index?__path=:path*"},
        {"source": "/healthz", "destination": "/api/index?__path=__healthz"},
        {"source": "/((?!assets/|favicon).*)", "destination": "/index.html"},
    ],
    "headers": [{"source": "/(.*)", "headers": [
        {"key": "X-Content-Type-Options", "value": "nosniff"},
        {"key": "Referrer-Policy", "value": "strict-origin-when-cross-origin"},
        {"key": "X-Frame-Options", "value": "SAMEORIGIN"},
    ]}],
}


def main() -> int:
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").exists():
        print("build the frontend first: cd frontend && npm run build", file=sys.stderr)
        return 2
    keep = OUT / ".vercel"  # the link to the Vercel project survives rebuilds
    saved = None
    if keep.exists():
        saved = OUT.parent / ".vercel-link-tmp"
        shutil.rmtree(saved, ignore_errors=True)
        shutil.move(str(keep), str(saved))
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    if saved:
        shutil.move(str(saved), str(keep))

    shutil.copytree(dist, OUT / "public")
    (OUT / "api").mkdir()
    shutil.copy2(ROOT / "deploy" / "vercel" / "index.py", OUT / "api" / "index.py")
    bundle = OUT / "securefin"
    for name in SERVICES:
        shutil.copytree(ROOT / "services" / name / "app", bundle / "services" / name / "app", ignore=IGNORE)
    shutil.copytree(ROOT / "contracts" / "securefin_contracts", bundle / "contracts" / "securefin_contracts",
                    ignore=IGNORE)
    for folder in ("ai_core", "prompts", "policies"):
        shutil.copytree(ROOT / folder, bundle / folder, ignore=IGNORE)
    (OUT / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (OUT / ".python-version").write_text("3.12\n", encoding="utf-8")
    (OUT / "vercel.json").write_text(json.dumps(VERCEL, indent=2) + "\n", encoding="utf-8")
    (OUT / ".vercelignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    files = sum(1 for p in OUT.rglob("*") if p.is_file() and ".vercel" not in p.parts)
    print(f"built {OUT} ({files} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
