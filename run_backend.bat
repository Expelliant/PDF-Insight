@echo off
cd backend
echo Installing dependencies...
pip install -r requirements.txt
echo Starting Flask server...
python app.py
pause
