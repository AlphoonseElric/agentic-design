#!/bin/bash
# start-studio.sh — Launch LangGraph Studio

set -e

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# Activate Python 3.13 venv
source .venv313/bin/activate

# Start the server
echo "🚀 Starting LangGraph Studio..."
echo "   Open your browser to the URL shown below:"
echo ""

langgraph dev
