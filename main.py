def parse_native_pdf(pdf_bytes):
    html_lines = []
    diagnostic_logs = []
    
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_num, page in enumerate(pdf.pages):
            page_width = page.width
            words = page.extract_words()
            
            if page_num == 0:
                print(f"=== [DIAGNÓSTICO] Detectada página 1 con ancho: {page_width:.2f} px ===")
            
            # Agrupar palabras en la misma línea basados en coord Y tolerance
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
                    
                # Leer la siguiente línea para validación de acciones mayúsculas
                next_text = ""
                if index + 1 < len(sorted_y):
                    next_line_words = sorted(lines_dict[sorted_y[index + 1]], key=lambda w: w['x0'])
                    next_text = " ".join(w['text'] for w in next_line_words).strip()

                x0 = line_words[0]['x0']
                type = "action"
                word_count = len(text.split())
                
                # CÁLCULOS RELATIVOS
                if x0 < (page_width * 0.20) and text.isupper() and re.match(r'^(INT\.|EXT\.|INT\/EXT\.|INTERIOR|EXTERIOR)', text, re.I):
                    type = "scene"
                elif x0 < (page_width * 0.20):
                    type = "action"
                elif (page_width * 0.35) <= x0 <= (page_width * 0.55) and text.isupper() and not re.match(r'^\d+$', text):
                    # Validación estricta: Max 4 palabras y subsiguiente no mayúscula
                    if word_count <= 4 and not next_text.isupper():
                        type = "character"
                    else:
                        type = "action"
                elif (page_width * 0.25) <= x0 <= (page_width * 0.40) and text.startswith('(') and text.endswith(')'):
                    type = "parenthetical"
                elif (page_width * 0.20) <= x0 <= (page_width * 0.40):
                    type = "dialogue"
                else: 
                    type = "action"
                    
                html_lines.append({"type": type, "text": text})
                
                if len(diagnostic_logs) < 10:
                    diagnostic_logs.append(f"  [{len(diagnostic_logs) + 1}] [x0: {x0:.2f}] [Class: {type.upper()}] -> {text}")

    print("=== PRIMEROS 10 BLOQUES CLASIFICADOS ===")
    for log in diagnostic_logs:
        print(log)
    print("========================================")

    return merge_and_generate_html(html_lines)
