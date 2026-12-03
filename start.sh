#!/bin/bash

# --- SELF HEALING BUILD ---
# If dist folder is missing (due to build phase failure), build it now.
if [ ! -d "dashboard/dist" ]; then
    echo "⚠️ Dashboard Build Missing. Building at Runtime..."
    cd dashboard
    npm install
    npm run build
    cd ..
    echo "✅ Runtime Build Complete."
fi
# --------------------------

# Start the Bot in background
# Two pollers on the same token make Telegram reject both ("Conflict: terminated
# by other getUpdates request"), so this is switchable: set RUN_BOT_IN_WEB=false
# when the bot runs as its own worker service.
if [ "${RUN_BOT_IN_WEB:-true}" = "false" ]; then
    echo "RUN_BOT_IN_WEB=false -> not starting the bot in this container."
else
    echo "Starting Telegram Bot..."
    python bot.py &
fi

# Start the API in foreground (so Railway keeps the container alive based on this port)
echo "Starting Dashboard API..."
uvicorn api:app --host 0.0.0.0 --port $PORT
