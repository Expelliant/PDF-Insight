from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import os
import sys
import fitz  # PyMuPDF
from pdf2image import convert_from_path
import pytesseract
import tempfile
import shutil
from werkzeug.utils import secure_filename
import platform
import google.generativeai as genai
from dotenv import load_dotenv
import json
from gtts import gTTS
import io

# Load environment variables
load_dotenv()

app = Flask(__name__, static_folder='../frontend', static_url_path='')
CORS(app)

# Configuration
UPLOAD_FOLDER = 'uploads'
AUDIO_FOLDER = 'audio_cache'
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
ALLOWED_EXTENSIONS = {'pdf'}

# Create directories
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(AUDIO_FOLDER, exist_ok=True)

@app.route('/')
def index():
    return app.send_static_file('index.html')

# Configure Gemini with Dynamic Selection
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
# Global storage for available models
available_model_names = []
model = None

def get_working_model():
    global available_model_names
    if not GEMINI_API_KEY:
        return None
    
    genai.configure(api_key=GEMINI_API_KEY)
    
    # Priority list of models to try
    priority_models = [
        'gemini-2.0-flash-exp',
        'gemini-1.5-flash',
        'gemini-1.5-pro',
        'gemini-pro',
    ]
    
    print("🔍 Testing available Gemini models...")
    
    # First, get actually available models from API
    available_model_names = []
    try:
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                name = m.name.replace('models/', '')
                # STRICT FILTER: Only use Gemini models, ignore Gemma/PaLM
                if 'gemini' in name.lower():
                    available_model_names.append(name)
    except Exception as e:
        print(f"Warning: Could not list models: {e}")
        available_model_names = priority_models

    # Sort available models by priority
    available_model_names.sort(key=lambda x: priority_models.index(x) if x in priority_models else 999)

    # Try to find the first working model
    for model_name in available_model_names:
        try:
            print(f"   Testing {model_name}...")
            test_model = genai.GenerativeModel(model_name)
            test_model.generate_content("Hi")
            print(f"   ✅ Success! Using model: {model_name}")
            return test_model
        except Exception as e:
            print(f"   ❌ {model_name} failed: {e}")

    print("❌ Could not find any working Gemini model.")
    return None

def generate_content_with_fallback(prompt, force_json=False):
    """
    Attempts to generate content using the current model.
    If a quota error (429) occurs, it tries other available models.
    """
    global model
    
    if not model:
        raise Exception("No model configured")

    config = {"response_mime_type": "application/json"} if force_json else None

    try:
        if config:
            return model.generate_content(prompt, generation_config=config)
        else:
            return model.generate_content(prompt)
    except Exception as e:
        error_str = str(e)
        if "429" in error_str or "Quota exceeded" in error_str:
            print(f"⚠️ Quota exceeded for current model. Attempting fallback...")
            
            # Try other models in our available list
            for model_name in available_model_names:
                # Skip the current one (we assume model.model_name might be accessible, or just try all)
                try:
                    print(f"   🔄 Switching to fallback model: {model_name}")
                    fallback_model = genai.GenerativeModel(model_name)
                    response = fallback_model.generate_content(prompt)
                    
                    # If successful, update the global model to this new working one
                    model = fallback_model
                    print(f"   ✅ Fallback successful. Switched to {model_name}")
                    return response
                except Exception as fallback_error:
                    print(f"   ❌ Fallback to {model_name} failed: {fallback_error}")
                    continue
            
            raise Exception("All models exhausted. Please try again later.")
        else:
            raise e

if GEMINI_API_KEY:
    model = get_working_model()
else:
    print("⚠️ WARNING: GEMINI_API_KEY not found in .env file. AI features will not work.")

# Windows-specific configuration
if platform.system() == 'Windows':
    # Common Tesseract installation paths on Windows
    tesseract_paths = [
        r'C:\Program Files\Tesseract-OCR\tesseract.exe',
        r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
        r'C:\Users\{}\AppData\Local\Programs\Tesseract-OCR\tesseract.exe'.format(os.getenv('USERNAME')),
    ]
    
    # Find Tesseract executable
    tesseract_cmd = None
    for path in tesseract_paths:
        if os.path.exists(path):
            tesseract_cmd = path
            break
    
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        print(f"✅ Found Tesseract at: {tesseract_cmd}")
    else:
        print("❌ Tesseract not found. Please install it or update the path.")
    
    # Common Poppler installation paths on Windows
    poppler_paths = [
        r'C:\poppler\bin',
        r'C:\Program Files\poppler\bin',
        r'C:\tools\poppler\bin',
        r'C:\Users\{}\scoop\apps\poppler\current\bin'.format(os.getenv('USERNAME')),
    ]
    
    # Find Poppler path
    poppler_path = None
    for path in poppler_paths:
        if os.path.exists(path) and os.path.exists(os.path.join(path, 'pdftoppm.exe')):
            poppler_path = path
            break
    
    if poppler_path:
        print(f"✅ Found Poppler at: {poppler_path}")
    else:
        print("❌ Poppler not found. Please install it or update the path.")


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def extract_text_from_pdf(pdf_path):
    """
    Extract text from PDF using PyMuPDF and OCR fallback
    """
    try:
        # Load PDF pages
        doc = fitz.open(pdf_path)
        
        # Convert to images with Windows-specific poppler path
        if platform.system() == 'Windows' and 'poppler_path' in globals() and poppler_path:
            images = convert_from_path(pdf_path, poppler_path=poppler_path)
        else:
            try:
                images = convert_from_path(pdf_path)
            except Exception as e:
                print(f"Warning: Could not convert PDF to images: {e}")
                images = [None] * len(doc)
        
        results = []
        full_text = ""
        
        # Process each page
        for i in range(len(doc)):
            page = doc.load_page(i)
            text = page.get_text("text")  # Preserves line breaks
            
            # Check if text is mostly empty — then OCR fallback
            if len(text.strip()) < 20 and i < len(images) and images[i] is not None:
                try:
                    text = pytesseract.image_to_string(images[i])
                    # Calculate average confidence with data mode
                    ocr_data = pytesseract.image_to_data(images[i], output_type=pytesseract.Output.DATAFRAME)
                    ocr_data = ocr_data[ocr_data.text.notnull() & (ocr_data.text != "")]
                    
                    if not ocr_data.empty:
                        avg_conf = ocr_data['conf'].replace(-1, float('nan')).mean()
                    else:
                        avg_conf = 50  # Default if no valid OCR data
                    
                    method = "OCR (Tesseract)"
                except Exception as ocr_error:
                    print(f"OCR Error on page {i+1}: {ocr_error}")
                    avg_conf = 25  # Low confidence for failed OCR
                    method = "OCR (Failed)"
                    text = f"[OCR Failed: {str(ocr_error)}]"
            else:
                avg_conf = 100  # Native text from PyMuPDF
                method = "PyMuPDF"
            
            results.append({
                'page': i + 1,
                'method': method,
                'confidence': round(avg_conf, 2) if avg_conf is not None else "N/A",
                'text': text
            })
            full_text += text + "\n\n"
        
        doc.close()
        return results, full_text
        
    except Exception as e:
        raise Exception(f"Error processing PDF: {str(e)}")

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint with system info"""
    system_info = {
        "status": "healthy",
        "message": "PDF Text Extractor API is running",
        "platform": platform.system(),
        "python_version": sys.version.split()[0],
        "gemini_configured": model is not None
    }
    return jsonify(system_info)

@app.route('/extract', methods=['POST'])
def extract_text():
    """Main endpoint for PDF text extraction. Handles single or multiple files."""
    try:
        files = request.files.getlist('file')
        if not files or files[0].filename == '':
            return jsonify({"error": "No file provided"}), 400
        
        # Check permissions
        for file in files:
            if not allowed_file(file.filename):
                return jsonify({"error": f"Invalid file type: {file.filename}. Only PDF allowed."}), 400

        all_results = []
        combined_text = ""
        combined_stats = {
            "total_pages": 0,
            "ocr_pages": 0,
            "pymupdf_pages": 0,
            "average_confidence": 0
        }
        
        file_count = 0
        total_conf_sum = 0
        total_conf_count = 0

        # Process each file
        for file in files:
            filename = secure_filename(file.filename)
            temp_path = os.path.join(UPLOAD_FOLDER, filename)
            file.save(temp_path)
            
            try:
                results, full_text = extract_text_from_pdf(temp_path)
                
                # Update stats
                file_pages = len(results)
                combined_stats["total_pages"] += file_pages
                combined_stats["ocr_pages"] += len([r for r in results if 'OCR' in r['method']])
                combined_stats["pymupdf_pages"] += (file_pages - len([r for r in results if 'OCR' in r['method']]))
                
                valid_confidences = [r['confidence'] for r in results if isinstance(r['confidence'], (int, float))]
                if valid_confidences:
                    total_conf_sum += sum(valid_confidences)
                    total_conf_count += len(valid_confidences)

                # Append to response
                all_results.extend(results) # In a real multi-doc app, we might want to segregate by filename
                combined_text += f"\n--- Document: {filename} ---\n{full_text}"
                file_count += 1

            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)

        if total_conf_count > 0:
            combined_stats["average_confidence"] = round(total_conf_sum / total_conf_count, 2)

        response_data = {
            "status": "success",
            "file_count": file_count,
            "statistics": combined_stats,
            "pages": all_results,
            "full_text": combined_text
        }
        
        return jsonify(response_data)
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/analyze', methods=['POST'])
def analyze_pdf():
    """Analyze PDF content using Gemini with enhanced prompts for Context and Graph"""
    if not model:
        return jsonify({"error": "Gemini API key not configured or no working model found"}), 503

    try:
        data = request.json
        text = data.get('text', '')
        pages = data.get('pages', []) # Receive pages for complexity analysis
        
        if not text:
            return jsonify({"error": "No text provided"}), 400

        # Truncate text (Gemini 1.5 can handle vast context, but keeping safe limit if using Pro)
        # Flash 1.5 has 1M token window, so 30k chars is tiny. Let's bump it up safely.
        truncated_text = text[:100000] 
        
        # Prepare pages context
        pages_context = ""
        if pages:
            for p in pages:
                page_num = p.get('page', '?')
                page_text = p.get('text', '')[:300] 
                pages_context += f"Page {page_num}: {page_text}\n...\n"
        
        prompt = f"""
        Analyze the following text (which may be from one or multiple combined PDFs) and provide:
        
        1. Main Features: A bulleted list of the main topics or features described.
        2. Key Values: Identify key numerical values or statistics. IMPORTANT: You MUST provide context for each number. 
           - Bad: "500", "12%"
           - Good: "500 Employees in 2023", "12% Revenue Growth year-over-year"
        3. Reading Level: A short phrase indicating complexity.
        4. Sentiment: A descriptive phrase indicating tone.
        5. Summary: A list of 3-5 key bullet points summarizing the document.
        6. Keywords: A list of 5-10 important keywords.
        7. Complexity Analysis:
            - Analyze complexity page by page (1-10 score).
            - Provide 2-3 bullet points explaining the trend.
        8. FAQ:
            - Generate 5-10 frequently asked questions and their concise answers based on the document.
        9. Flashcards:
            - Identify 5-10 key terms, concepts, or dates.
            - Provide a concise definition or explanation for the "back" of the card.
        
        Text Context:
        {truncated_text}
        
        Pages Context:
        {pages_context}
        
        Format the output as JSON with keys:
        - 'main_features' (list of strings)
        - 'numerical_values' (list of strings. Example format: "Value - Context")
        - 'reading_level' (string)
        - 'sentiment' (string)
        - 'summary' (list of strings)
        - 'keywords' (list of strings)
        - 'complexity_scores' (list of objects: {{'page': int, 'score': int}})
        - 'complexity_explanation' (list of strings)
        - 'faq': [ {{"question": "...", "answer": "..."}} ]
        - 'flashcards': [ {{"front": "Term", "back": "Definition"}} ]
        """
        
        # Call with force_json=True
        response = generate_content_with_fallback(prompt, force_json=True)
        
        # Robust JSON Extraction using Regex
        import re
        txt = response.text
        # Find the first '{' and the last '}' (DOTALL is needed, but [\s\S] is explicit)
        match = re.search(r'\{[\s\S]*\}', txt)
        
        if match:
            json_str = match.group(0)
        else:
            json_str = txt # Hope for the best
            
        try:
            analysis = json.loads(json_str)
        except json.JSONDecodeError as e:
            msg = f"❌ JSON Parse Error: {e}\n❌ Raw Response: {txt}\n"
            print(msg)
            # Write to file so we can inspect it
            with open("error_log.txt", "w", encoding="utf-8") as f:
                f.write(msg)
            
            # Fallback simple structure
            analysis = {
                "main_features": ["Error parsing AI response"],
                "numerical_values": [],
                "reading_level": "N/A",
                "sentiment": "N/A",
                "summary": ["Could not generate summary."],
                "keywords": [],
                "complexity_scores": [],
                "complexity_explanation": [],
                "faq": [],
                "flashcards": [],
                "raw_response": txt
            }
            
        return jsonify(analysis)

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/tts', methods=['POST'])
def generate_audio():
    """Generate audio from text using gTTS"""
    try:
        data = request.json
        text = data.get('text', '')
        
        if not text:
            return jsonify({"error": "No text provided"}), 400

        # Create unique filename based on hash or timestamp
        import hashlib
        filename = hashlib.md5(text.encode()).hexdigest() + ".mp3"
        filepath = os.path.join(AUDIO_FOLDER, filename)
        
        # Check cache
        if not os.path.exists(filepath):
            tts = gTTS(text=text, lang='en')
            tts.save(filepath)
            
        return send_file(filepath, mimetype='audio/mpeg')

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/chat', methods=['POST'])
def chat_with_pdf():
    """Chat with PDF content using Gemini"""
    if not model:
        return jsonify({"error": "Gemini API key not configured or no working model found"}), 503

    try:
        data = request.json
        text = data.get('context', '')
        question = data.get('question', '')
        history = data.get('history', [])
        
        if not text or not question:
            return jsonify({"error": "Context and question are required"}), 400

        truncated_text = text[:100000]
        
        # Format history
        history_text = ""
        if history:
            history_text = "Conversation History:\n"
            for msg in history:
                role = "User" if msg['type'] == 'user' else "Assistant"
                history_text += f"{role}: {msg['text']}\n"
        
        prompt = f"""
        You are a helpful assistant answering questions about the provided document context (which may be a single PDF or extensive multi-PDF report).
        Use the provided text context to answer the user's question.
        If the answer is not in the context, say "I cannot find the answer in the document."
        
        Context:
        {truncated_text}
        
        {history_text}
        
        User Question: {question}
        """
        
        response = generate_content_with_fallback(prompt)
        return jsonify({"answer": response.text})

    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    print("🚀 Starting PDF Text Extractor API...")
    app.run(debug=True, host='0.0.0.0', port=5000)