from app import app, ensure_seed

# Ensure DB & demo data exist when running under Gunicorn/Render
ensure_seed()
