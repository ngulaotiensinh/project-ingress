"""
Azure Functions entry point using FastAPI with ASGI adapter.
"""
import azure.functions as func
import sys
import os

# Add the current directory to path for proper imports
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from main import app as fastapi_app

# Wrap FastAPI app with Azure Functions ASGI middleware
app = func.AsgiFunctionApp(app=fastapi_app, http_auth_level=func.AuthLevel.ANONYMOUS)
