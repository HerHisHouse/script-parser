from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import httpx
import pdfplumber
from pdf2image import convert_from_bytes
import pytesseract
import io
import re

app = FastAPI()

class ParseRequest(BaseModel):
    pdf_url: str

def clean_character_name(name: str) -> str:
    """
    Limpia los modificadores de personaje (ej: 'PAT (CONT'D)' -> 'PAT').
    """
    cleaned = re.sub(r'\s*\([^)]*\)', '', name)
    return cleaned.strip().upper()

def merge_and_generate_html(parsed_lines):
    html = '<div class="script">\n'
    raw_text_lines = []
    
    if not parsed_lines:
        return html + "</div>", ""
        
    current_type = parsed_lines[0]['type']
    current_text_blocks = [parsed_lines[0]['text']]
    
    for line in parsed_lines[1:]:
        if line['type'] == current_type and current_type in ["action", "dialogue"]:
            current_text_blocks.append(line['text'])
        else:
            merged_text = " ".join(current_text_blocks).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            html += f'  <p class="{current_type}">{merged_text}</p>\n'
            raw_text_lines.append(merged_text)
            current_type = line['type']
            current_text_blocks = [line['text']]
            
    merged_text = " ".join(current_text_blocks).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    html += f'  <p class="{current_type}">{merged_text}</p>\n'
    raw_text_lines.append(merged_text)
    
    html += '</div>'
    raw_text = "\n".join(raw_text_lines)
    return html, raw_text


def parse_native_pdf(pdf_bytes):
    html_lines = []
    diagnostic_logs = []
    
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_num, page in enumerate(pdf.pages):
            page_width = page.width
            words = page.extract_words()
            
            if page_num == 0:
                print(f"=== [DIAGNÓSTICO] Detectada página 1 con ancho: {page_width:.2f} px ===")
            
            lines_dict = {}
            for word in words:
                y = round(word['top'])
                if y not in lines_dict:
                    lines_dict[y] = []
                lines_dict[y].append(word)
                
            sorted_y = sorted(lines_dict.keys())
            
            for index, y in enumerate(sorted_y):
                line_words = sorted(lines_dict[y], key=lambda w: w['x0'])
                text = " ".join(w['text'] for w in line_words).strip()
                if not text:
                    continue
                    
                next_text = ""
                if index + 1 < len(sorted_y):
                    next_line_words = sorted(lines_dict[sorted_y[index + 1]], key=lambda w: w['x0'])
                    next_text = " ".join(w['text'] for w in next_line_words).strip()

                x0 = line_words[0]['x0']
                line_type = "action"
                word_count = len(text.split())
                
                if x0 < (page_width * 0.20) and text.isupper() and re.match(r'^(INT\.|EXT\.|INT\/EXT\.|INTERIOR|EXTERIOR)', text, re.I):
                    line_type = "scene"
                elif x0 < (page_width * 0.20):
                    line_type = "action"
                elif (page_width * 0.35) <= x0 <= (page_width * 0.55) and text.isupper() and not re.match(r'^\d+$', text):
                    if word_count <= 4 and not next_text.isupper():
                        line_type = "character"
                    else:
                        line_type = "action"
                elif (page_width * 0.25) <= x0 <= (page_width * 0.40) and text.startswith('(') and text.endswith(')'):
                    line_type = "parenthetical"
                elif (page_width * 0.20) <= x0 <= (page_width * 0.40):
                    line_type = "dialogue"
                else: 
                    line_type = "action"

                final_text = clean_character_name(text) if line_type == "character" else text
                html_lines.append({"type": line_type, "text": final_text})
                
                if len(diagnostic_logs) < 10:
                    diagnostic_logs.append(f"  [{len(diagnostic_logs) + 1}] [x0: {x0:.2f}] [Class: {line_type.upper()}] -> {final_text}")

    print("=== PRIMEROS 10 BLOQUES CLASIFICADOS ===")
    for log in diagnostic_logs:
        print(log)
    print("========================================")

    return merge_and_generate_html(html_lines)


def parse_scanned_pdf(pdf_bytes):
    images = convert_from_bytes(pdf_bytes, fmt="png")
    html_lines = []
    
    scene_regex = re.compile(r'^(INT\.|EXT\.|INT\/EXT\.|INTERIOR|EXTERIOR)', re.I)
    char_regex = re.compile(r'^([A-ZÁÉÍÓÚÑ0-9\-\.]+\s*){1,3}$')
    paren_regex = re.compile(r'^\(.*\)$')
    last_type = "action"
    
    for img in images:
        text = pytesseract.image_to_string(img, lang="spa+eng")
        raw_lines = [l.strip() for l in text.split('\n') if l.strip()]
        
        for line_text in raw_lines:
            line_type = "action"
            if scene_regex.match(line_text) and line_text.isupper():
                line_type = "scene"
            elif char_regex.match(line_text) and line_text.isupper() and not scene_regex.match(line_text):
                if not re.match(r'^\d+$', line_text):
                    line_type = "character"
            elif paren_regex.match(line_text):
                line_type = "parenthetical"
            elif last_type in ['character', 'parenthetical', 'dialogue']:
                if line_text.isupper() and not ('?' in line_text or '!' in line_text) and len(line_text.split()) < 3:
                    line_type = "action"
                else:
                    line_type = "dialogue"
            else:
                line_type = "action"

            final_text = clean_character_name(line_text) if line_type == "character" else line_text
            html_lines.append({"type": line_type, "text": final_text})
            last_type = line_type
            
    return merge_and_generate_html(html_lines)


@app.post("/parse")
async def parse_pdf_endpoint(request: ParseRequest):
    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.get(request.pdf_url)
            response.raise_for_status()
            pdf_bytes = response.content
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error descargando PDF: {str(e)}")

    is_native = False
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            extracted_text = ""
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    extracted_text += text
                if len(extracted_text) > 50:
                    is_native = True
                    break
    except Exception:
        pass

    try:
        if is_native:
            html, raw_text = parse_native_pdf(pdf_bytes)
        else:
            html, raw_text = parse_scanned_pdf(pdf_bytes)
            
        return {"html": html, "raw_text": raw_text}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error parseando PDF: {str(e)}")
