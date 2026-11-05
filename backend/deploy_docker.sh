#!/bin/bash
set -e

# Configuration
RG_NAME="ingress-backend-rg"
LOCATION="eastasia"
ACR_NAME="taskingressacr"
PLAN_NAME="taskingress-plan"
APP_NAME="taskingress-app"

# 1. Create Resource Group
echo "Creating Resource Group..."
az group create --name $RG_NAME --location $LOCATION

# 2. Create ACR
echo "Creating Azure Container Registry ($ACR_NAME)..."
az acr create --resource-group $RG_NAME --name $ACR_NAME --sku Basic --admin-enabled true

# 3. Login to ACR (Skipped - using Cloud Build)
echo "Logging into ACR... (Skipped)"
# az acr login --name $ACR_NAME

# 4. Build and Push Image
echo "Building and Pushing Docker Image..."
# Note: We build from current directory (.)
az acr build --registry $ACR_NAME --image taskingress-backend:latest .

# 5. Create App Service Plan (F1 Free Tier)
echo "Creating App Service Plan ($PLAN_NAME)..."
# F1 is Free Tier. --is-linux required for Docker.
az appservice plan create --name $PLAN_NAME --resource-group $RG_NAME --sku F1 --is-linux

# 6. Create Web App
echo "Creating Web App ($APP_NAME)..."
# Retrieve ACR credentials
ACR_USERNAME=$(az acr credential show --name $ACR_NAME --query username --output tsv)
ACR_PASSWORD=$(az acr credential show --name $ACR_NAME --query passwords[0].value --output tsv)

az webapp create --resource-group $RG_NAME \
    --plan $PLAN_NAME \
    --name $APP_NAME \
    --deployment-container-image-name "$ACR_NAME.azurecr.io/taskingress-backend:latest" \
    --docker-registry-server-url "https://$ACR_NAME.azurecr.io" \
    --docker-registry-server-user $ACR_USERNAME \
    --docker-registry-server-password $ACR_PASSWORD

# 7. Configure Settings
echo "Configuring App Settings..."
az webapp config appsettings set --resource-group $RG_NAME --name $APP_NAME --settings \
    WEBSITES_PORT=8000 \
    TELEGRAM_SESSION_PATH="/app/anon" \
    API_ID="${API_ID:?API_ID is required}" \
    API_HASH="${API_HASH:?API_HASH is required}" \
    PHONE_NUMBER="${PHONE_NUMBER:?PHONE_NUMBER is required}" \
    OPENAI_API_KEY="${OPENAI_API_KEY:?OPENAI_API_KEY is required}" \
    DB_URL="${DB_URL:?DB_URL is required}"

echo "--------------------------------------------------"
echo "Deployment Complete!"
echo "URL: https://$APP_NAME.azurewebsites.net"
echo "IMPORTANT: Please check the Azure Portal to configure DB_URL, OPENAI_API_KEY, API_ID, API_HASH, etc."
echo "--------------------------------------------------"
