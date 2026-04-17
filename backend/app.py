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
import sqlite3
import bcrypt
import jwt
import datetime
from functools import wraps

# Load environment variables
load_dotenv()

app = Flask(__name__, static_folder='../frontend', static_url_path='')
CORS(app)

# ─── Configuration ─────────────────────────────────────────────────────────────
UPLOAD_FOLDER = 'uploads'
AUDIO_FOLDER  = 'audio_cache'
DB_PATH       = 'pdfinsight.db'
JWT_SECRET    = os.getenv('JWT_SECRET', 'pdfinsight_secret_key_change_in_prod')
MAX_ANALYSES  = 5
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {'pdf'}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(AUDIO_FOLDER,  exist_ok=True)

# ─── SQLite DB Init ─────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        username     TEXT    UNIQUE NOT NULL,
        email        TEXT    UNIQUE NOT NULL,
        password_hash TEXT   NOT NULL,
        created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS analyses (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id       INTEGER REFERENCES users(id),
        filename      TEXT,
        stats         TEXT,
        analysis_html TEXT,
        chat_history  TEXT DEFAULT '[]',
        created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    # Migration: check if chat_history exists
    try:
        c.execute('ALTER TABLE analyses ADD COLUMN chat_history TEXT DEFAULT "[]"')
    except sqlite3.OperationalError:
        pass # Already exists
    conn.commit()
    conn.close()

init_db()

# ─── Auth helpers ───────────────────────────────────────────────────────────────
def make_token(user_id, email, username):
    payload = {
        'user_id':  user_id,
        'email':    email,
        'username': username,
        'exp':      datetime.datetime.utcnow() + datetime.timedelta(days=7)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm='HS256')

def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth = request.headers.get('Authorization', '')
        if not auth.startswith('Bearer '):
            return jsonify({'error': 'Token missing'}), 401
        token = auth.split(' ', 1)[1]
        try:
            data = jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
        except jwt.ExpiredSignatureError:
            return jsonify({'error': 'Token expired'}), 401
        except jwt.InvalidTokenError:
            return jsonify({'error': 'Invalid token'}), 401
        return f(data, *args, **kwargs)
    return decorated

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# ─── Static routes ──────────────────────────────────────────────────────────────
@app.route('/')
def landing():
    return app.send_static_file('landing.html')

@app.route('/auth')
def auth_page():
    return app.send_static_file('auth.html')

@app.route('/app')
def app_page():
    return app.send_static_file('app.html')

@app.route('/extracted')
def extracted_page():
    return app.send_static_file('extracted.html')

@app.route('/chat')
def chat_page():
    return app.send_static_file('chat.html')

# ─── Auth routes ────────────────────────────────────────────────────────────────
@app.route('/register', methods=['POST'])
def register():
    data = request.json or {}
    username = (data.get('username') or '').strip()
    email    = (data.get('email')    or '').strip().lower()
    password = (data.get('password') or '').strip()

    if not username or not email or not password:
        return jsonify({'error': 'All fields are required'}), 400
    if len(password) < 6:
        return jsonify({'error': 'Password must be at least 6 characters'}), 400

    pw_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    conn = get_db()
    try:
        conn.execute(
            'INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)',
            (username, email, pw_hash)
        )
        conn.commit()
        row = conn.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
        token = make_token(row['id'], email, username)
        return jsonify({'token': token, 'username': username}), 201
    except sqlite3.IntegrityError as e:
        if 'username' in str(e):
            return jsonify({'error': 'Username already taken'}), 409
        return jsonify({'error': 'Email already registered'}), 409
    finally:
        conn.close()

@app.route('/login', methods=['POST'])
def login():
    data = request.json or {}
    email    = (data.get('email')    or '').strip().lower()
    password = (data.get('password') or '').strip()

    if not email or not password:
        return jsonify({'error': 'Email and password are required'}), 400

    conn = get_db()
    try:
        row = conn.execute('SELECT * FROM users WHERE email = ?', (email,)).fetchone()
        if not row:
            return jsonify({'error': 'Invalid email or password'}), 401
        if not bcrypt.checkpw(password.encode(), row['password_hash'].encode()):
            return jsonify({'error': 'Invalid email or password'}), 401
        token = make_token(row['id'], email, row['username'])
        return jsonify({'token': token, 'username': row['username']})
    finally:
        conn.close()

# ─── History routes ─────────────────────────────────────────────────────────────
@app.route('/history', methods=['GET'])
@token_required
def get_history(token_data):
    conn = get_db()
    try:
        rows = conn.execute(
            'SELECT id, filename, stats, created_at FROM analyses '
            'WHERE user_id = ? ORDER BY created_at DESC LIMIT ?',
            (token_data['user_id'], MAX_ANALYSES)
        ).fetchall()
        result = []
        for r in rows:
            stats = json.loads(r['stats']) if r['stats'] else {}
            result.append({
                'id':         r['id'],
                'filename':   r['filename'],
                'stats':      stats,
                'created_at': r['created_at']
            })
        return jsonify(result)
    finally:
        conn.close()

@app.route('/save-analysis', methods=['POST'])
@token_required
def save_analysis(token_data):
    data = request.json or {}
    filename      = data.get('filename', 'Untitled')
    stats         = json.dumps(data.get('stats', {}))
    analysis_html = data.get('analysis_html', '')

    conn = get_db()
    try:
        # Enforce cap: keep only last (MAX_ANALYSES - 1) then insert new
        existing = conn.execute(
            'SELECT id FROM analyses WHERE user_id = ? ORDER BY created_at ASC',
            (token_data['user_id'],)
        ).fetchall()
        if len(existing) >= MAX_ANALYSES:
            # Delete oldest
            ids_to_delete = [r['id'] for r in existing[:len(existing) - MAX_ANALYSES + 1]]
            conn.executemany('DELETE FROM analyses WHERE id = ?', [(i,) for i in ids_to_delete])

        conn.execute(
            'INSERT INTO analyses (user_id, filename, stats, analysis_html) VALUES (?, ?, ?, ?)',
            (token_data['user_id'], filename, stats, analysis_html)
        )
        conn.commit()
        new_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        return jsonify({'id': new_id, 'message': 'Saved successfully'}), 201
    finally:
        conn.close()

@app.route('/analysis/<int:analysis_id>', methods=['GET'])
@token_required
def get_analysis(token_data, analysis_id):
    conn = get_db()
    try:
        row = conn.execute(
            'SELECT * FROM analyses WHERE id = ? AND user_id = ?',
            (analysis_id, token_data['user_id'])
        ).fetchone()
        if not row:
            return jsonify({'error': 'Analysis not found'}), 404
        stats = json.loads(row['stats']) if row['stats'] else {}
        chat_history = json.loads(row['chat_history']) if row['chat_history'] else []
        return jsonify({
            'id':            row['id'],
            'filename':      row['filename'],
            'stats':         stats,
            'analysis_html': row['analysis_html'],
            'chat_history':  chat_history,
            'created_at':    row['created_at']
        })
    finally:
        conn.close()

@app.route('/analysis/<int:analysis_id>', methods=['DELETE'])
@token_required
def delete_analysis(token_data, analysis_id):
    conn = get_db()
    try:
        conn.execute(
            'DELETE FROM analyses WHERE id = ? AND user_id = ?',
            (analysis_id, token_data['user_id'])
        )
        conn.commit()
        return jsonify({'message': 'Deleted'})
    finally:
        conn.close()

@app.route('/analysis/<int:analysis_id>/chat-history', methods=['POST'])
@token_required
def save_chat_history(token_data, analysis_id):
    data = request.json or {}
    history = json.dumps(data.get('history', []))
    conn = get_db()
    try:
        conn.execute(
            'UPDATE analyses SET chat_history = ? WHERE id = ? AND user_id = ?',
            (history, analysis_id, token_data['user_id'])
        )
        conn.commit()
        return jsonify({'message': 'History saved'})
    finally:
        conn.close()

# ─── Gemini Model Setup ─────────────────────────────────────────────────────────
GEMINI_API_KEY      = os.getenv('GEMINI_API_KEY')
available_model_names = []
model = None

def get_working_model():
    global available_model_names
    if not GEMINI_API_KEY:
        return None

    genai.configure(api_key=GEMINI_API_KEY)
    priority_models = [
        'gemini-2.0-flash-exp',
        'gemini-1.5-flash',
        'gemini-1.5-pro',
        'gemini-pro',
    ]
    print("Testing available Gemini models...")
    available_model_names = []
    try:
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                name = m.name.replace('models/', '')
                if 'gemini' in name.lower() or 'gemma' in name.lower():
                    available_model_names.append(name)
    except Exception as e:
        print(f"Warning: Could not list models: {e}")
        available_model_names = priority_models

    available_model_names.sort(key=lambda x: priority_models.index(x) if x in priority_models else 999)
    if not available_model_names:
        available_model_names = priority_models

    for model_name in available_model_names:
        try:
            print(f"   Testing {model_name}...")
            test_model = genai.GenerativeModel(model_name)
            test_model.generate_content("Hi")
            print(f"   Success! Using model: {model_name}")
            return test_model
        except Exception as e:
            print(f"   {model_name} failed: {e}")

    print("Error: Could not find any working Gemini model.")
    return None

def generate_content_with_fallback(prompt, force_json=False):
    global model
    if not model:
        raise Exception("No model configured")
    config = None
    if force_json and 'gemini' in model.model_name.lower():
        config = {"response_mime_type": "application/json"}
    try:
        return model.generate_content(prompt, generation_config=config) if config else model.generate_content(prompt)
    except Exception as e:
        if "429" in str(e) or "Quota exceeded" in str(e):
            for model_name in available_model_names:
                try:
                    fallback = genai.GenerativeModel(model_name)
                    resp = fallback.generate_content(prompt)
                    model = fallback
                    return resp
                except Exception:
                    continue
            raise Exception("All models exhausted. Please try again later.")
        raise e

if GEMINI_API_KEY:
    model = get_working_model()
else:
    print("Warning: GEMINI_API_KEY not found. AI features will not work.")

# ─── Windows / Tesseract / Poppler setup ───────────────────────────────────────
if platform.system() == 'Windows':
    tesseract_paths = [
        r'C:\Program Files\Tesseract-OCR\tesseract.exe',
        r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
        r'C:\Users\{}\AppData\Local\Programs\Tesseract-OCR\tesseract.exe'.format(os.getenv('USERNAME')),
    ]
    tesseract_cmd = next((p for p in tesseract_paths if os.path.exists(p)), None)
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        print(f"Found Tesseract at: {tesseract_cmd}")
    else:
        print("Tesseract not found.")

    poppler_paths = [
        r'C:\poppler\bin',
        r'C:\Program Files\poppler\bin',
        r'C:\tools\poppler\bin',
        r'C:\Users\{}\scoop\apps\poppler\current\bin'.format(os.getenv('USERNAME')),
    ]
    poppler_path = next(
        (p for p in poppler_paths if os.path.exists(p) and os.path.exists(os.path.join(p, 'pdftoppm.exe'))),
        None
    )
    if poppler_path:
        print(f"Found Poppler at: {poppler_path}")
    else:
        print("Poppler not found.")

# ─── Utility ────────────────────────────────────────────────────────────────────
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def extract_text_from_pdf(pdf_path):
    try:
        doc = fitz.open(pdf_path)

        # Try to get page images for OCR (Poppler required on Windows)
        images = []
        try:
            if platform.system() == 'Windows' and 'poppler_path' in globals() and poppler_path:
                images = convert_from_path(pdf_path, poppler_path=poppler_path, dpi=200)
            else:
                images = convert_from_path(pdf_path, dpi=200)
        except Exception as e:
            print(f"Warning: Could not convert PDF to images (OCR unavailable): {e}")
            images = [None] * len(doc)

        results = []
        full_text = ""

        for i in range(len(doc)):
            page = doc.load_page(i)
            method = "PyMuPDF"

            # ── Strategy 1: native text via blocks (more complete than "text" mode) ──
            try:
                blocks = page.get_text("blocks", flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_DEHYPHENATE)
                text_parts = [b[4].strip() for b in blocks if len(b) > 6 and b[6] == 0 and b[4].strip()]
                text = "\n".join(text_parts)
            except Exception:
                text = page.get_text("text")

            # ── Strategy 2: form field / widget text (PDF forms) ──
            try:
                widget_texts = []
                for widget in page.widgets():
                    label = widget.field_name or ""
                    value = widget.field_value or ""
                    if value:
                        widget_texts.append(f"{label}: {value}" if label else value)
                if widget_texts:
                    text = text + "\n" + "\n".join(widget_texts)
                    method = "PyMuPDF + Form Fields"
            except Exception:
                pass

            # ── Strategy 3: annotation text (comments, sticky notes, etc.) ──
            try:
                annot_texts = []
                for annot in page.annots():
                    content = annot.info.get("content", "").strip()
                    if content:
                        annot_texts.append(content)
                if annot_texts:
                    text = text + "\n" + "\n".join(annot_texts)
            except Exception:
                pass

            # ── Strategy 4: OCR fallback for scanned / image-heavy pages ──
            avg_conf = 100
            if len(text.strip()) < 50 and i < len(images) and images[i] is not None:
                try:
                    ocr_text = pytesseract.image_to_string(images[i])
                    ocr_data = pytesseract.image_to_data(images[i], output_type=pytesseract.Output.DATAFRAME)
                    ocr_data = ocr_data[ocr_data.text.notnull() & (ocr_data.text.str.strip() != "")]
                    avg_conf = ocr_data['conf'].replace(-1, float('nan')).mean() if not ocr_data.empty else 50
                    if len(ocr_text.strip()) > len(text.strip()):
                        text = ocr_text
                        method = "OCR (Tesseract)"
                except Exception as ocr_error:
                    avg_conf = 0
                    if not text.strip():
                        text = f"[Scanned page — OCR unavailable: {str(ocr_error)}]"
                        method = "OCR (Failed)"
            elif len(text.strip()) < 50:
                if not text.strip():
                    text = "[No text detected on this page]"
                    method = "Empty Page"

            results.append({
                'page':       i + 1,
                'method':     method,
                'confidence': round(avg_conf, 2) if avg_conf is not None else "N/A",
                'text':       text.strip()
            })
            full_text += text.strip() + "\n\n"

        doc.close()
        return results, full_text
    except Exception as e:
        raise Exception(f"Error processing PDF: {str(e)}")


# ─── Core API routes ────────────────────────────────────────────────────────────
@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({
        "status":            "healthy",
        "message":           "PDF Insight API is running",
        "platform":          platform.system(),
        "python_version":    sys.version.split()[0],
        "gemini_configured": model is not None
    })

@app.route('/extract', methods=['POST'])
def extract_text():
    try:
        files = request.files.getlist('file')
        if not files or files[0].filename == '':
            return jsonify({"error": "No file provided"}), 400
        for file in files:
            if not allowed_file(file.filename):
                return jsonify({"error": f"Invalid file type: {file.filename}"}), 400

        all_results   = []
        combined_text = ""
        combined_stats = {"total_pages": 0, "ocr_pages": 0, "pymupdf_pages": 0, "average_confidence": 0}
        file_count = total_conf_sum = total_conf_count = 0

        for file in files:
            filename  = secure_filename(file.filename)
            temp_path = os.path.join(UPLOAD_FOLDER, filename)
            file.save(temp_path)
            try:
                results, full_text = extract_text_from_pdf(temp_path)
                combined_stats["total_pages"]   += len(results)
                combined_stats["ocr_pages"]     += len([r for r in results if 'OCR' in r['method']])
                combined_stats["pymupdf_pages"] += len([r for r in results if 'OCR' not in r['method']])
                valid_confs = [r['confidence'] for r in results if isinstance(r['confidence'], (int, float))]
                if valid_confs:
                    total_conf_sum   += sum(valid_confs)
                    total_conf_count += len(valid_confs)
                all_results.extend(results)
                combined_text += f"\n--- Document: {filename} ---\n{full_text}"
                file_count += 1
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)

        if total_conf_count > 0:
            combined_stats["average_confidence"] = round(total_conf_sum / total_conf_count, 2)

        return jsonify({
            "status":     "success",
            "file_count": file_count,
            "statistics": combined_stats,
            "pages":      all_results,
            "full_text":  combined_text
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/analyze', methods=['POST'])
def analyze_pdf():
    if not model:
        return jsonify({"error": "Gemini API key not configured or no working model found"}), 503
    try:
        data  = request.json
        text  = data.get('text', '')
        pages = data.get('pages', [])
        if not text:
            return jsonify({"error": "No text provided"}), 400

        truncated_text = text[:100000]
        pages_context  = ""
        if pages:
            for p in pages:
                pages_context += f"Page {p.get('page','?')}: {p.get('text','')[:300]}\n...\n"

        prompt = f"""
        Analyze the following text (from one or multiple PDFs) and provide:
        1. Main Features: A bulleted list of the main topics or features described.
        2. Key Values: Identify key numerical values or statistics with context.
           - Good: "500 Employees in 2023", "12% Revenue Growth year-over-year"
        3. Reading Level: A short phrase indicating complexity.
        4. Sentiment: A descriptive phrase indicating tone.
        5. Summary: A list of 3-5 key bullet points summarizing the document.
        6. Keywords: A list of 5-10 important keywords.
        7. Complexity Analysis:
            - Analyze complexity page by page (1-10 score).
            - Provide 2-3 bullet points explaining the trend.
        8. FAQ: 5-10 frequently asked questions and concise answers.
        9. Flashcards: 5-10 key terms with definitions.

        Text Context:
        {truncated_text}

        Pages Context:
        {pages_context}

        Format output as JSON with keys:
        - 'main_features' (list of strings)
        - 'numerical_values' (list of strings)
        - 'reading_level' (string)
        - 'sentiment' (string)
        - 'summary' (list of strings)
        - 'keywords' (list of strings)
        - 'complexity_scores' (list of {{'page': int, 'score': int}})
        - 'complexity_explanation' (list of strings)
        - 'faq': [{{'question': '...', 'answer': '...'}}]
        - 'flashcards': list of objects, each with 'front' (the key term from the document) and 'back' (its definition or explanation). Example: [{{'front': 'Machine Learning', 'back': 'A subset of AI that enables systems to learn from data without being explicitly programmed.'}}]
        """

        response = generate_content_with_fallback(prompt, force_json=True)
        import re
        txt   = response.text
        match = re.search(r'\{[\s\S]*\}', txt)
        json_str = match.group(0) if match else txt

        try:
            analysis = json.loads(json_str)
        except json.JSONDecodeError as e:
            with open("error_log.txt", "w", encoding="utf-8") as f:
                f.write(f"JSON Parse Error: {e}\nRaw: {txt}")
            analysis = {
                "main_features": ["Error parsing AI response"],
                "numerical_values": [], "reading_level": "N/A", "sentiment": "N/A",
                "summary": ["Could not generate summary."], "keywords": [],
                "complexity_scores": [], "complexity_explanation": [],
                "faq": [], "flashcards": [], "raw_response": txt
            }
        return jsonify(analysis)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/tts', methods=['POST'])
def generate_audio():
    try:
        data = request.json
        text = data.get('text', '')
        if not text:
            return jsonify({"error": "No text provided"}), 400
        import hashlib
        filename = hashlib.md5(text.encode()).hexdigest() + ".mp3"
        filepath = os.path.join(AUDIO_FOLDER, filename)
        if not os.path.exists(filepath):
            gTTS(text=text, lang='en').save(filepath)
        return send_file(filepath, mimetype='audio/mpeg')
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/chat', methods=['POST'])
def chat_with_pdf():
    if not model:
        return jsonify({"error": "Gemini API key not configured or no working model found"}), 503
    try:
        data     = request.json
        text     = data.get('context', '')
        question = data.get('question', '')
        history  = data.get('history', [])
        analysis_id = data.get('analysis_id')

        # If no context but analysis_id is there, fetch from DB
        if not text and analysis_id:
            conn = get_db()
            try:
                row = conn.execute('SELECT analysis_html FROM analyses WHERE id = ?', (analysis_id,)).fetchone()
                if row:
                    text = row['analysis_html']
            finally:
                conn.close()

        if not text or not question:
            return jsonify({"error": "Context and question are required"}), 400

        history_text = ""
        if history:
            history_text = "Conversation History:\n"
            for msg in history:
                role = "User" if msg['type'] == 'user' else "Assistant"
                history_text += f"{role}: {msg['text']}\n"

        prompt = f"""
        You are a helpful assistant answering questions about the provided document.
        Use the context to answer. If the answer is not in the context, say "I cannot find the answer in the document."

        Context:
        {text[:100000]}

        {history_text}

        User Question: {question}
        """
        response = generate_content_with_fallback(prompt)
        return jsonify({"answer": response.text})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    print("Starting PDF Insight API...")
    app.run(debug=True, host='0.0.0.0', port=5000)