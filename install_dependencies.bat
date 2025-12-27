@echo off
echo ================================
echo PDF Text Extractor Setup Script
echo ================================
echo.

:: Check if Python is installed
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ Python is not installed or not in PATH
    echo Please install Python from https://python.org
    pause
    exit /b 1
)

echo ✅ Python is installed
echo.

:: Install Python dependencies
echo 📦 Installing Python dependencies...
pip install Flask Flask-CORS PyMuPDF pdf2image pytesseract Pillow Werkzeug

if %errorlevel% neq 0 (
    echo ❌ Failed to install Python dependencies
    pause
    exit /b 1
)

echo ✅ Python dependencies installed
echo.

:: Check if Tesseract is installed
tesseract --version >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ Tesseract is not installed or not in PATH
    echo.
    echo Please install Tesseract:
    echo 1. Download from: https://github.com/UB-Mannheim/tesseract/wiki
    echo 2. Install to: C:\Program Files\Tesseract-OCR
    echo 3. Add to PATH: C:\Program Files\Tesseract-OCR
    echo.
    set /p choice="Continue without Tesseract? (y/n): "
    if /i "%choice%" neq "y" (
        pause
        exit /b 1
    )
) else (
    echo ✅ Tesseract is installed
)

echo.

:: Check if Poppler is installed
pdftoppm -h >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ Poppler is not installed or not in PATH
    echo.
    echo Please install Poppler:
    echo 1. Download from: https://github.com/oschwartz10612/poppler-windows/releases
    echo 2. Extract to: C:\poppler
    echo 3. Add to PATH: C:\poppler\bin
    echo.
    set /p choice="Continue without Poppler? (y/n): "
    if /i "%choice%" neq "y" (
        pause
        exit /b 1
    )
) else (
    echo ✅ Poppler is installed
)

echo.
echo ================================
echo Setup Complete!
echo ================================
echo.
echo To start the application:
echo 1. Open Command Prompt
echo 2. Navigate to your project folder
echo 3. Run: python app.py
echo.
echo Then open your browser to: http://localhost:5000
echo.
pause