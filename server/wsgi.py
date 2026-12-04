"""Production WSGI entry point for the Flask-Socket.IO gateway."""

from app import create_app

app = create_app()
