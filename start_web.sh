#!/bin/bash

echo "🚀 Starting StockAgent Web Interface"
echo "===================================="
echo ""

# Check if API keys are set
if [ -z "$OPENAI_API_KEY" ] && [ -z "$GOOGLE_API_KEY" ]; then
    echo "⚠️  Warning: No API keys found!"
    echo "Please set either OPENAI_API_KEY or GOOGLE_API_KEY"
    echo ""
    echo "For OpenAI:"
    echo "  export OPENAI_API_KEY=your_key_here"
    echo ""
    echo "For Google Gemini:"
    echo "  export GOOGLE_API_KEY=your_key_here"
    echo ""
fi

# Start Flask backend
echo "📡 Starting Flask backend server on port 5000..."
python app.py &
BACKEND_PID=$!

sleep 3

# Open frontend
echo "🌐 Opening web interface..."
if command -v xdg-open &> /dev/null; then
    xdg-open frontend/index.html
elif command -v open &> /dev/null; then
    open frontend/index.html
else
    echo "Please open frontend/index.html in your browser"
fi

echo ""
echo "✅ StockAgent is running!"
echo "   Backend: http://localhost:5000"
echo "   Frontend: Open frontend/index.html in your browser"
echo ""
echo "Press Ctrl+C to stop the server"

# Wait for Ctrl+C
trap "kill $BACKEND_PID; exit" INT
wait $BACKEND_PID
