@echo off
echo =====================================
echo PDF Text Extractor Diagnostic Script
echo =====================================
echo.

:: Check Python
echo [1/5] Checking Python...
python --version
if %errorlevel% neq 0 (
    echo ❌ Python not found
) else (
    echo ✅ Python is working
)
echo.

:: Check pip packages
echo [2/5] Checking Python packages...
python -c "import flask; print('✅ Flask:', flask.__version__)" 2>nul || echo ❌ Flask not installed
python -c "import fitz; print('✅ PyMuPDF:', fitz.__version__)" 2>nul || echo ❌ PyMuPDF not installed
python -c "import pytesseract; print('✅ pytesseract available')" 2>nul || echo ❌ pytesseract not installed
python -c "from pdf2image import convert_from_path; print('✅ pdf2image available')" 2>nul || echo ❌ pdf2image not installed
echo.

:: Check Tesseract
echo [3/5] Checking Tesseract...
tesseract --version 2>nul
if %errorlevel% neq 0 (
    echo ❌ Tesseract not found in PATH
    echo Checking common locations:
    if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" (
        echo ✅ Found at: C:\Program Files\Tesseract-OCR\tesseract.exe
        echo ⚠️  But not in PATH. Add C:\Program Files\Tesseract-OCR to PATH
    )
    if exist "C:\Program Files (x86)\Tesseract-OCR\tesseract.exe" (
        echo ✅ Found at: C:\Program Files (x86)\Tesseract-OCR\tesseract.exe
        echo ⚠️  But not in PATH. Add C:\Program Files (x86)\Tesseract-OCR to PATH
    )
) else (
    echo ✅ Tesseract is working
)
echo.

:: Check Poppler
echo [4/5] Checking Poppler...
pdftoppm -h >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ Poppler not found in PATH
    echo Checking common locations:
    if exist "C:\poppler\bin\pdftoppm.exe" (
        echo ✅ Found at: C:\poppler\bin\pdftoppm.exe
        echo ⚠️  But not in PATH. Add C:\poppler\bin to PATH
    )
    if exist "C:\Program Files\poppler\bin\pdftoppm.exe" (
        echo ✅ Found at: C:\Program Files\poppler\bin\pdftoppm.exe
        echo ⚠️  But not in PATH. Add C:\Program Files\poppler\bin to PATH
    )
) else (
    echo ✅ Poppler is working
)
echo.

:: Check API
echo [5/5] Testing API (if running)...
curl -s http://localhost:5000/health >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ API not responding (may not be running)
    echo Start the API with: python app.py
) else (
    echo ✅ API is responding
)
echo.

echo =====================================
echo Diagnostic Complete
echo =====================================
echo.

:: Show PATH
echo Current PATH includes:
echo %PATH%
echo.

echo If you see any ❌ errors above, please fix them before running the application.
echo.
pause