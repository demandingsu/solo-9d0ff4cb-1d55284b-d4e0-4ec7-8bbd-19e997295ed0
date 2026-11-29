"""gunicorn / flask 本地调试入口：python -m wsgi 或 gunicorn wsgi:app。"""

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
