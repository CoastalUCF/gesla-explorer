"""WSGI entry point for production servers, e.g.::

    gunicorn --workers 2 --threads 4 gesla_explorer.wsgi:app
"""
from .app import create_app

app = create_app()
