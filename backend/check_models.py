import google.generativeai as genai
import os
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv('GEMINI_API_KEY')
if not api_key:
    print("No API key found in .env")
else:
    genai.configure(api_key=api_key)
    print("Listing available models...")
    try:
        found_any = False
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                print(f"Found model: {m.name}")
                found_any = True
                # Test generation
                try:
                    model = genai.GenerativeModel(m.name)
                    response = model.generate_content("Test")
                    print(f"  ✅ SUCCESS: {m.name} works.")
                except Exception as e:
                    print(f"  ❌ FAIL: {m.name} failed. Error: {e}")
        
        if not found_any:
            print("No models with generateContent capability found.")
            
    except Exception as e:
        print(f"Error listing models: {e}")
