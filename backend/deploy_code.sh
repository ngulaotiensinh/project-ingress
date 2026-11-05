#!/bin/bash
set -e

# Configuration
RG_NAME="ingress-backend-rg"
LOCATION="eastasia"
PLAN_NAME="taskingress-plan"
APP_NAME="taskingress-app-code" 
RUNTIME="PYTHON:3.11"

# 1. Create Resource Group (if not exists)
echo "Creating/Updating Resource Group..."
az group create --name $RG_NAME --location $LOCATION

# 2. Create App Service Plan (F1 Free Tier, Linux)
echo "Creating App Service Plan ($PLAN_NAME)..."
az appservice plan create --name $PLAN_NAME --resource-group $RG_NAME --sku F1 --is-linux

# 3. Create Web App (Code)
echo "Creating Web App ($APP_NAME)..."
az webapp create --resource-group $RG_NAME --plan $PLAN_NAME --name $APP_NAME --runtime $RUNTIME

# 4. Configure Settings & Startup Command
echo "Configuring App Settings..."
# Startup command for FastAPI with Uvicorn
STARTUP_CMD="uvicorn main:app --host 0.0.0.0 --port 8000"

az webapp config set --resource-group $RG_NAME --name $APP_NAME --startup-file "$STARTUP_CMD"

az webapp config appsettings set --resource-group $RG_NAME --name $APP_NAME --settings \
    SCM_DO_BUILD_DURING_DEPLOYMENT=true \
    WEBSITES_PORT=8000 \
    TELEGRAM_SESSION_PATH="/home/site/wwwroot/anon" \
    API_ID="${API_ID:?API_ID is required}" \
    API_HASH="${API_HASH:?API_HASH is required}" \
    PHONE_NUMBER="${PHONE_NUMBER:?PHONE_NUMBER is required}" \
    OPENAI_API_KEY="${OPENAI_API_KEY:?OPENAI_API_KEY is required}" \
    DB_URL="${DB_URL:?DB_URL is required}"

# 5. Zip and Deploy
echo "Zipping and Deploying code..."
# Exclude venv, __pycache__, etc.
zip -r deploy.zip . -x "*.git*" "*.venv*" "__pycache__*" "deploy_docker.sh" "deploy_code.sh" "function_app.py" "local.settings.json" "host.json"

az webapp deployment source config-zip --resource-group $RG_NAME --name $APP_NAME --src deploy.zip

echo "--------------------------------------------------"
echo "Deployment Complete!"
echo "URL: https://$APP_NAME.azurewebsites.net"
echo "--------------------------------------------------"
