import base64
import datetime
import json
import os
import random
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SUPABASE_URL = os.environ["SUPABASE_URL"].strip().rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()
GEMINI_KEY = os.environ["GEMINI_API_KEY"].strip()
MAX_PER_CATEGORY = int(os.environ.get("MAX_PER_CATEGORY", "12"))
MIN_CLINICAL_SCORE = 7

USER_AGENT = "PedsReelsClinical/3.0 (High-Impact Pediatric Literature & Audio Digest)"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"gemini-3.5-flash-lite:generateContent?key={GEMINI_KEY}"
)
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

PEDS_POPULATION = (
    '("Child"[Mesh] OR "Adolescent"[Mesh] OR "Infant"[Mesh] OR '
    "pediatric*[tiab] OR paediatric*[tiab] OR child*[tiab] OR "
    "adolescen*[tiab] OR infant*[tiab] OR neonat*[tiab])"
)

HIGH_YIELD_STUDY_TYPES = (
    '("Practice Guideline"[pt] OR "Guideline"[pt] OR "Consensus Development Conference"[pt] OR '
    '"Randomized Controlled Trial"[pt] OR "Clinical Trial, Phase III"[pt] OR '
    '"Clinical Trial, Phase II"[pt] OR "Multicenter Study"[pt] OR '
    '"Systematic Review"[pt] OR "Meta-Analysis"[pt] OR '
    '("Review"[pt] AND (guideline*[ti] OR consensus[ti] OR statement[ti] OR recommendation*[ti])))'
)

STRICT_EXCLUSIONS = (
    'NOT ("Case Reports"[pt] OR "Letter"[pt] OR "Editorial"[pt] OR '
    '"Comment"[pt] OR "Published Erratum"[pt] OR "Clinical Trial Protocol"[pt] OR "Preprint"[pt]) '
    'NOT ("Animals"[Mesh] NOT "Humans"[Mesh]) '
    'NOT ("study protocol"[ti] OR mice[tiab] OR murine[tiab] OR "in vitro"[tiab] OR zebrafish[tiab])'
)

FLAGSHIP_JOURNALS = {
    "the new england journal of medicine",
    "lancet (london, england)",
    "the lancet",
    "jama",
    "bmj (clinical research ed.)",
    "the lancet. child & adolescent health",
    "the lancet. diabetes & endocrinology",
    "the lancet. oncology",
    "the lancet. haematology",
    "journal of clinical oncology : official journal of the american society of clinical oncology",
    "blood",
    "blood advances",
    "pediatric blood & cancer",
    "jama pediatrics",
    "pediatrics",
    "diabetes care",
    "the journal of clinical endocrinology and metabolism",
    "cochrane database of systematic reviews",
}

# Subspecialties run before gen_peds so Big-4 subspecialty trials land in their exact specialty
QUERIES = [
    (
        "peds_heme_onc",
        "("
        '  ("Pediatr Blood Cancer"[Journal] OR "J Pediatr Hematol Oncol"[Journal] OR "Pediatr Hematol Oncol"[Journal]) '
        "  OR "
        '  (("J Clin Oncol"[Journal] OR "Blood"[Journal] OR "Blood Adv"[Journal] OR '
        '    "Lancet Oncol"[Journal] OR "Lancet Haematol"[Journal] OR "Leukemia"[Journal] OR '
        '    "Haematologica"[Journal] OR "Br J Haematol"[Journal] OR "Am J Hematol"[Journal] OR '
        '    "Transplant Cell Ther"[Journal] OR "Bone Marrow Transplant"[Journal] OR "Neuro Oncol"[Journal]) '
        f"   AND {PEDS_POPULATION}) "
        "  OR "
        '  (("N Engl J Med"[Journal] OR "Lancet"[Journal] OR "JAMA"[Journal] OR "BMJ"[Journal] OR '
        '    "Pediatrics"[Journal] OR "JAMA Pediatr"[Journal] OR "Lancet Child Adolesc Health"[Journal]) '
        f"   AND {PEDS_POPULATION} "
        '   AND ("Neoplasms"[Mesh] OR "Hematologic Diseases"[Mesh] OR '
        '        "Hematopoietic Stem Cell Transplantation"[Mesh] OR "Bone Marrow Transplantation"[Mesh] OR '
        '        leukemia[tiab] OR leukaemia[tiab] OR lymphoma[tiab] OR neuroblastoma[tiab] OR '
        '        sarcoma[tiab] OR medulloblastoma[tiab] OR "stem cell transplant*"[tiab] OR '
        '        "CAR-T"[tiab] OR "sickle cell"[tiab] OR thalassemia[tiab] OR hemophilia[tiab] OR '
        '        thrombocytopenia[tiab] OR neutropenia[tiab]))'
        f") AND {HIGH_YIELD_STUDY_TYPES} {STRICT_EXCLUSIONS}",
    ),
    (
        "peds_endo",
        "("
        '  ("Horm Res Paediatr"[Journal] OR "Pediatr Diabetes"[Journal] OR '
        '   "J Pediatr Endocrinol Metab"[Journal] OR "Ann Pediatr Endocrinol Metab"[Journal] OR '
        '   "Pediatr Obes"[Journal]) '
        "  OR "
        '  (("Lancet Diabetes Endocrinol"[Journal] OR "J Clin Endocrinol Metab"[Journal] OR '
        '    "Diabetes Care"[Journal] OR "Endocr Rev"[Journal] OR "Nat Rev Endocrinol"[Journal] OR '
        '    "Eur J Endocrinol"[Journal] OR "Diabetologia"[Journal] OR "Diabetes Obes Metab"[Journal] OR '
        '    "Clin Endocrinol (Oxf)"[Journal] OR "Thyroid"[Journal] OR "J Bone Miner Res"[Journal]) '
        f"   AND {PEDS_POPULATION}) "
        "  OR "
        '  (("N Engl J Med"[Journal] OR "Lancet"[Journal] OR "JAMA"[Journal] OR "BMJ"[Journal]) '
        f"   AND {PEDS_POPULATION} "
        '   AND ("Endocrine System Diseases"[Mesh] OR "Diabetes Mellitus"[Mesh] OR '
        '        "Growth Disorders"[Mesh] OR "Thyroid Diseases"[Mesh] OR "Puberty"[Mesh] OR '
        '        "Adrenal Gland Diseases"[Mesh] OR "Bone Diseases, Metabolic"[Mesh] OR '
        '        "Pediatric Obesity"[Mesh] OR diabetes[tiab] OR insulin[tiab] OR '
        '        thyroid[tiab] OR puberty[tiab] OR "growth hormone"[tiab] OR adrenal[tiab]))'
        f") AND {HIGH_YIELD_STUDY_TYPES} {STRICT_EXCLUSIONS}",
    ),
    (
        "gen_peds",
        "("
        '  ("Pediatrics"[Journal] OR "JAMA Pediatr"[Journal] OR '
        '   "Lancet Child Adolesc Health"[Journal] OR "Arch Dis Child"[Journal] OR '
        '   "J Pediatr"[Journal] OR "Eur J Pediatr"[Journal] OR "Acta Paediatr"[Journal] OR '
        '   "Pediatr Crit Care Med"[Journal] OR "Pediatr Infect Dis J"[Journal] OR '
        '   "J Pediatr Gastroenterol Nutr"[Journal] OR "Pediatr Pulmonol"[Journal]) '
        "  OR "
        '  (("N Engl J Med"[Journal] OR "Lancet"[Journal] OR "JAMA"[Journal] OR '
        '    "BMJ"[Journal] OR "Cochrane Database Syst Rev"[Journal]) '
        f"   AND {PEDS_POPULATION})"
        f") AND {HIGH_YIELD_STUDY_TYPES} {STRICT_EXCLUSIONS}",
    ),
]


def supabase_headers(extra=None):
    hdrs = {"apikey": SUPABASE_KEY}
    if SUPABASE_KEY.startswith("eyJ"):
        hdrs["Authorization"] = f"Bearer {SUPABASE_KEY}"
    if extra:
        hdrs.update(extra)
    return hdrs


def http_json(url, method="GET", headers=None, payload=None, timeout=65):
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        print(f"HTTP {e.code} on {url.split('?')[0]}: {err_body[:350]}")
        raise


def call_gemini_json(parts):
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    for attempt in range(3):
        try:
            res = http_json(
                GEMINI_ENDPOINT,
                method="POST",
                headers={"Content-Type": "application/json"},
                payload=payload,
                timeout=65,
            )
            raw = res["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 2:
                wait_s = 15 * (attempt + 1)
                print(f"Temporary Gemini error ({e.code}), waiting {wait_s}s...")
                time.sleep(wait_s)
            else:
                raise


def get_existing_pmids():
    pmids = set()
    offset = 0
    batch_size = 1000
    headers = supabase_headers()
    while True:
        url = f"{SUPABASE_URL}/rest/v1/reels?select=pmid&limit={batch_size}&offset={offset}"
        rows = http_json(url, headers=headers)
        if not rows:
            break
        for r in rows:
            if r.get("pmid"):
                pmids.add(str(r["pmid"]))
        if len(rows) < batch_size:
            break
        offset += batch_size
    return pmids


def search_pubmed(term):
    params = urllib.parse.urlencode({
        "db": "pubmed",
        "term": term,
        "reldate": 1095,
        "datetype": "pdat",
        "retmax": 5000,
        "retmode": "json",
    })
    data = http_json(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?{params}")
    res = data.get("esearchresult", {})
    return res.get("count", "0"), res.get("idlist", [])


def parse_safe_date(art):
    year = art.findtext(".//JournalIssue/PubDate/Year")
    if not year:
        medline_date = art.findtext(".//JournalIssue/PubDate/MedlineDate", "")
        m = re.search(r"\b(20\d{2})\b", medline_date)
        year = m.group(1) if m else None
    if not year or not year.isdigit():
        return None
    month_raw = (art.findtext(".//JournalIssue/PubDate/Month") or "01").strip()
    month_map = {
        "Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04",
        "May": "05", "Jun": "06", "Jul": "07", "Aug": "08",
        "Sep": "09", "Oct": "10", "Nov": "11", "Dec": "12",
    }
    if month_raw[:3].title() in month_map:
        mm = month_map[month_raw[:3].title()]
    elif month_raw.isdigit() and 1 <= int(month_raw) <= 12:
        mm = month_raw.zfill(2)
    else:
        mm = "01"
    candidate = f"{year}-{mm}-01"
    return candidate if re.match(r"^\d{4}-(0[1-9]|1[0-2])-01$", candidate) else None


def score_article_priority(art):
    pts = 0
    pub_types_lower = " ".join(art.get("pub_types", [])).lower()
    title_lower = art["title"].lower()
    journal_lower = art["journal"].lower()

    if any(k in pub_types_lower or k in title_lower for k in ("guideline", "consensus", "recommendation", "statement")):
        pts += 5
    if journal_lower in FLAGSHIP_JOURNALS:
        pts += 4
    if any(k in pub_types_lower for k in ("randomized controlled trial", "meta-analysis", "systematic review")):
        pts += 3
    if art.get("pmcid"):
        pts += 1
    return pts


def fetch_pubmed_xml(pmids):
    if not pmids:
        return []
    params = urllib.parse.urlencode({"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"})
    url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=45) as resp:
        root = ET.fromstring(resp.read())

    articles = []
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//MedlineCitation/PMID", "").strip()
        title_el = art.find(".//ArticleTitle")
        title = "".join(title_el.itertext()).strip() if title_el is not None else ""
        journal = art.findtext(".//Journal/Title", "").strip()
        pub_date = parse_safe_date(art)
        pub_types = [pt.text.strip() for pt in art.findall(".//PublicationTypeList/PublicationType") if pt.text]

        abs_parts = []
        for elem in art.findall(".//Abstract/AbstractText"):
            label = elem.attrib.get("Label")
            txt = "".join(elem.itertext()).strip()
            if txt:
                abs_parts.append(f"{label}: {txt}" if label else txt)
        abstract = "\n".join(abs_parts).strip()

        if not pmid or not title or len(abstract) < 180:
            continue

        doi, pmcid = None, None
        for aid in art.findall(".//PubmedData/ArticleIdList/ArticleId"):
            id_type = aid.attrib.get("IdType")
            val = (aid.text or "").strip()
            if id_type == "doi" and val:
                doi = val
            elif id_type == "pmc" and val:
                pmcid = val if val.startswith("PMC") else f"PMC{val}"

        articles.append({
            "pmid": pmid,
            "title": title,
            "journal": journal,
            "pub_date": pub_date,
            "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "doi": doi,
            "pmcid": pmcid,
            "raw_abstract": abstract,
            "pub_types": pub_types,
        })

    articles.sort(key=score_article_priority, reverse=True)
    return articles


def fetch_verified_refs(pmid):
    try:
        url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/MED/{pmid}/references?format=json&pageSize=6"
        data = http_json(url, timeout=15)
        refs = []
        for r in data.get("referenceList", {}).get("reference", []):
            ref_title = (r.get("title") or "").strip().rstrip(".")
            ref_id = r.get("id")
            if not ref_title:
                continue
            ref_url = (
                f"https://pubmed.ncbi.nlm.nih.gov/{ref_id}/"
                if ref_id and str(ref_id).isdigit()
                else (f"https://doi.org/{r['doi']}" if r.get("doi") else None)
            )
            if ref_url:
                refs.append({
                    "title": ref_title,
                    "citation": f"{r.get('journalAbbreviation', '')} ({r.get('pubYear', '')})".strip(),
                    "url": ref_url,
                })
        return refs[:6]
    except Exception:
        return []


def normalize_markdown(val):
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        return "\n\n".join(f"{k}:\n{v}" for k, v in val.items())
    if isinstance(val, list):
        return "\n".join(str(x) for x in val)
    return str(val or "")


def sanitize_visual_abstract(va):
    if not isinstance(va, dict):
        return None
    vtype = str(va.get("type") or "").strip()
    headline = []
    for s in (va.get("headline_stats") or [])[:3]:
        if isinstance(s, dict) and s.get("value") and s.get("label"):
            headline.append({
                "value": str(s["value"]).strip()[:24],
                "label": str(s["label"]).strip()[:34],
            })

    cleaned = {
        "type": vtype,
        "title": str(va.get("title") or "Visual Summary").strip()[:65],
        "headline_stats": headline,
    }

    if vtype == "comparison":
        bars = []
        for b in (va.get("bars") or [])[:3]:
            try:
                num = float(b.get("value"))
                if num >= 0 and b.get("label") and b.get("display"):
                    bars.append({
                        "label": str(b["label"]).strip()[:38],
                        "value": num,
                        "display": str(b["display"]).strip()[:22],
                    })
            except (TypeError, ValueError):
                continue
        if len(bars) >= 2:
            cleaned["bars"] = bars
            cleaned["note"] = str(va.get("note") or "").strip()[:90]
            return cleaned
        vtype = "stat_strip"

    if vtype == "flow":
        steps = []
        for st in (va.get("steps") or [])[:3]:
            if isinstance(st, dict) and st.get("stage") and st.get("detail"):
                steps.append({
                    "stage": str(st["stage"]).strip()[:32],
                    "detail": str(st["detail"]).strip()[:85],
                })
        if len(steps) >= 2:
            cleaned["type"] = "flow"
            cleaned["steps"] = steps
            return cleaned
        vtype = "stat_strip"

    if headline:
        cleaned["type"] = "stat_strip"
        return cleaned
    return None


def summarize_with_gemini(article, category):
    if category == "peds_heme_onc":
        folder_options = (
            "Leukemia & Lymphoma, Solid & CNS Tumors, BMT & Cellular Therapy, "
            "Benign Hematology & Coagulation, Hemoglobinopathies, Supportive Care & Onco-ID"
        )
    elif category == "peds_endo":
        folder_options = "Diabetes & DKA, Growth & Puberty, Thyroid, Adrenal & DSD, Bone & Calcium, Obesity & Lipids"
    else:
        folder_options = (
            "General Pediatrics, Infectious Disease, Neonatology, Respiratory & Allergy, "
            "Neurology & Development, Acute & Emergency Peds, GI & Nutrition"
        )

    prompt = f"""You are a senior pediatric clinical educator selecting ONLY high-yield, high-impact papers suitable for confident clinical practice.
Summarize STRICTLY from the provided abstract. Never invent statistics, dosing, thresholds, or claims.
Whenever visual/infographic data is generated in "visual_abstract", double-check every label, number, unit, and step to ensure ZERO wrong information, ZERO ambiguously confusing presentation, ZERO misspellings, and ZERO corrupted formatting.

Return valid JSON with these exact keys:
- "clinical_relevance_score": integer 1 to 10 rating bedside practice utility for a pediatrician or subspecialist (score <7 if purely administrative, health-economics modeling without clinical action, obscure questionnaire validation, or preliminary bench science)
- "impact_tier": choose ONE from ["Practice Guideline", "Landmark RCT", "Meta-Analysis / Systematic Review", "High-Impact Clinical Study"]
- "topic_folder": choose ONE best fit from [{folder_options}]
- "hook": 1 punchy sentence clinical takeaway (max 25 words)
- "key_bullets": array of 3 concise, actionable clinical bullets (max 24 words each)
- "evidence_badge": short label e.g. "Phase III RCT • n=640" or "2026 Consensus Guideline" or "Meta-Analysis • 18 Trials"
- "tags": array of 2-4 short clinical tags without #
- "deep_dive_markdown": single plain-text string with 3 clear headings: PICO Breakdown, Key Numbers & Outcomes, Clinical Caveats & Limitations
- "visual_abstract": object summarizing the core visual takeaway using ONLY verified abstract facts:
  * "headline_stats": array of 2-3 metric pills [{{"value":"e.g. n=840 or ↓ 34% or 5y EFS 88%","label":"2-4 word context"}}]
  * "type": choose "comparison" (ONLY if 2-3 arms share the exact same numeric unit like % survival, % response, or days), "flow" (for guidelines, diagnostic algorithms, or conditioning/treatment pathways), or "stat_strip"
  * "title": clear 3-7 word chart title
  * If type=="comparison": include "bars": [{{"label":"Arm name","value":88.4,"display":"88.4%"}}, ...] and "note": "p-value or HR/CI from abstract"
  * If type=="flow": include "steps": [{{"stage":"1. Target / Trigger","detail":"concise criterion"}}, {{"stage":"2. Regimen / Action","detail":"concise intervention"}}, {{"stage":"3. Clinical Target","detail":"concise outcome"}}]
- "exam_qa": array of 2 items:
  1) {{"type":"mcq","question":"board-style clinical vignette based strictly on this paper","options":["A. ...","B. ...","C. ...","D. ..."],"answer":"A","rationale":"1-2 sentences"}}
  2) {{"type":"qa","question":"rapid-fire clinic recall question","answer":"concise answer","rationale":"1 sentence"}}

TITLE: {article['title']}
JOURNAL: {article['journal']} ({article['pub_date']})
PUBLICATION TYPES: {', '.join(article.get('pub_types', []))}
ABSTRACT:
{article['raw_abstract']}
"""
    return call_gemini_json([{"text": prompt}])


def double_check_visual_abstract(article, raw_va):
    clean_va = sanitize_visual_abstract(raw_va)
    if not clean_va:
        return None, False

    qa_prompt = f"""You are a strict Medical Visual Quality Auditor.
Double-check the generated visual infographic JSON below against the source PubMed abstract for ALL 4 failure modes:
1. Wrong info: any number, percentage, unit, threshold, or direction of effect not explicitly supported by the abstract.
2. Ambiguously confusing presentation: incompatible units compared on the same bar chart, unclear labels, or misleading context.
3. Misspellings: any misspelled drug names, medical terms, abbreviations, or garbled symbols.
4. Corrupted text: cut-off phrases or broken formatting.

If you find ANY issue, either fix it cleanly in "corrected_visual" (keeping the exact same JSON schema) or set "approved": false if a reliable visual cannot be made.

SOURCE ABSTRACT:
{article['raw_abstract']}

GENERATED VISUAL JSON:
{json.dumps(clean_va)}

Return JSON: {{"approved": true, "issues_found": "none or brief description", "corrected_visual": <verified visual JSON object>}}"""

    try:
        time.sleep(3)
        audit = call_gemini_json([{"text": qa_prompt}])
        if not audit.get("approved"):
            return None, False
        verified_va = sanitize_visual_abstract(audit.get("corrected_visual") or clean_va)
        return (verified_va, True) if verified_va else (None, False)
    except Exception as e:
        print(f"Visual QA audit fallback for PMID {article['pmid']}: {e}")
        return clean_va, False


def verify_image_bytes(img_bytes):
    if not img_bytes or len(img_bytes) < 8192 or len(img_bytes) > 3_500_000:
        return None
    if img_bytes[:3] == b"\xff\xd8\xff" and b"\xff\xd9" in img_bytes[-64:]:
        return "image/jpeg"
    if img_bytes[:8] == b"\x89PNG\r\n\x1a\n" and b"IEND" in img_bytes[-64:]:
        return "image/png"
    if img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def fetch_and_verify_pmc_figure(article):
    pmcid = article.get("pmcid")
    if not pmcid:
        return None, None

    try:
        pmc_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
        req = urllib.request.Request(pmc_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=18) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        fig_blocks = re.findall(r"<figure\b[^>]*>(.*?)</figure>", html, flags=re.DOTALL | re.IGNORECASE)
        candidates = []
        for block in fig_blocks[:3]:
            img_m = re.search(
                r'<img\b[^>]+src=["\']((?:https://cdn\.ncbi\.nlm\.nih\.gov)?/pmc/blobs/[^"\']+\.(?:jpg|jpeg|png|webp))["\']',
                block,
                flags=re.IGNORECASE,
            )
            if not img_m:
                continue
            img_url = img_m.group(1)
            if img_url.startswith("/"):
                img_url = "https://cdn.ncbi.nlm.nih.gov" + img_url
            cap_m = re.search(r"<figcaption\b[^>]*>(.*?)</figcaption>", block, flags=re.DOTALL | re.IGNORECASE)
            raw_cap = re.sub(r"<[^>]+>", " ", cap_m.group(1) if cap_m else "")
            raw_cap = re.sub(r"\s+", " ", raw_cap).strip()
            candidates.append((img_url, raw_cap[:500]))

        for img_url, raw_cap in candidates[:2]:
            img_req = urllib.request.Request(img_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(img_req, timeout=15) as img_resp:
                img_bytes = img_resp.read()

            mime_type = verify_image_bytes(img_bytes)
            if not mime_type:
                continue

            vision_prompt = f"""Double-check this peer-reviewed medical article image before displaying it on a mobile clinical revision card.
Reject ("approved": false) if ANY of the following apply:
1. Corrupted, blurry, cut-off, low-resolution, or unreadable text/axes on a phone screen.
2. Wrong, irrelevant, or mismatched image (e.g., publisher logo, author portrait, raw laboratory gel/blot, or purely administrative CONSORT box with no clinical takeaway).
3. Ambiguously confusing presentation without self-explanatory labels, or visible misspellings/garbled text.

Approve ("approved": true) ONLY clean, legible clinical algorithms, flowcharts, graphical abstracts, survival/outcome curves, or forest plots that directly aid clinical understanding of the paper below.

PAPER TITLE: {article['title']}
ORIGINAL CAPTION: {raw_cap}

Return JSON: {{"approved": true, "clean_caption": "1 clear clinical sentence explaining the figure takeaway (max 28 words)"}}"""

            b64_img = base64.b64encode(img_bytes).decode("ascii")
            time.sleep(3)
            vision_res = call_gemini_json([
                {"inlineData": {"mimeType": mime_type, "data": b64_img}},
                {"text": vision_prompt},
            ])
            if vision_res.get("approved") and vision_res.get("clean_caption"):
                return img_url, str(vision_res["clean_caption"]).strip()
    except Exception as e:
        print(f"PMC figure check skipped for {pmcid}: {e}")

    return None, None


def upsert_reel(record):
    url = f"{SUPABASE_URL}/rest/v1/reels"
    headers = supabase_headers({
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates",
    })
    http_json(url, method="POST", headers=headers, payload=record)


def upload_storage_bytes(object_path, raw_bytes, mime_type):
    url = f"{SUPABASE_URL}/storage/v1/object/podcasts/{object_path}"
    hdrs = {
        "User-Agent": USER_AGENT,
        **supabase_headers({"Content-Type": mime_type, "x-upsert": "true"}),
    }
    req = urllib.request.Request(url, data=raw_bytes, method="POST", headers=hdrs)
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read()
    return f"{SUPABASE_URL}/storage/v1/object/public/podcasts/{object_path}"


def generate_morning_podcast(saved_records):
    """Generates a 2-host studio morning podcast via gemini-3.8-flash-tts and compresses to MP3."""
    if len(saved_records) < 2:
        return

    top_papers = sorted(saved_records, key=lambda r: r.get("clinical_score", 8), reverse=True)[:6]
    bundle = "\n\n".join(
        f"PAPER {i+1} [{p['category']} | {p['journal']}]: {p['title']}\n"
        f"HOOK: {p['hook']}\nBULLETS: {' | '.join(p.get('key_bullets') or [])}"
        for i, p in enumerate(top_papers)
    )

    script_prompt = f"""Write a crisp, engaging 3-minute clinical morning podcast dialogue between two pediatricians, "Alex" and "Maya", discussing today's highest-impact papers across General Pediatrics, Pediatric Endocrinology, and Pediatric Hematology/Oncology/BMT.
Speak naturally like colleagues on morning rounds—no robotic bullet lists, no stage directions in brackets, and strictly verified numbers from the text. Keep to 10–12 conversational turns (420–500 words total).
Return JSON: {{"title": "Episode title", "turns": [{{"speaker": "Alex", "text": "..."}}, {{"speaker": "Maya", "text": "..."}}]}}

PAPERS:
{bundle}"""

    try:
        script_data = call_gemini_json([{"text": script_prompt}])
        turns = script_data.get("turns") or []
        if len(turns) < 2:
            return

        content_items = [
            {
                "type": "text",
                "text": str(t.get("text") or "").strip(),
                "annotations": [{
                    "type": "speech_metadata",
                    "speaker": "Maya" if t.get("speaker") == "Maya" else "Alex",
                    "style": (
                        "engaged, insightful pediatric subspecialist co-host"
                        if t.get("speaker") == "Maya"
                        else "warm, crisp, conversational medical podcast host"
                    ),
                }],
            }
            for t in turns
            if str(t.get("text") or "").strip()
        ]

        tts_payload = {
            "model": "gemini-3.8-flash-tts",
            "input": [{"type": "user_input", "content": content_items}],
            "response_format": {"type": "audio"},
            "generation_config": {
                "speech_config": {
                    "speakers": [
                        {"speaker": "Alex", "voice": "Puck"},
                        {"speaker": "Maya", "voice": "Kore"},
                    ]
                }
            },
        }

        res = http_json(
            GEMINI_INTERACTIONS_URL,
            method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY},
            payload=tts_payload,
            timeout=110,
        )

        b64_audio = ""
        for step in res.get("steps") or []:
            if step.get("type") == "model_output":
                for c in step.get("content") or []:
                    if c.get("type") == "audio" and c.get("data"):
                        b64_audio = c["data"]

        if not b64_audio:
            print("Podcast TTS returned empty audio; skipping.")
            return

        wav_bytes = base64.b64decode(b64_audio)
        hk_today = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)).strftime("%Y-%m-%d")

        audio_bytes = wav_bytes
        ext, mime = "wav", "audio/wav"
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as wf:
                wf.write(wav_bytes)
                wav_path = wf.name
            mp3_path = wav_path.replace(".wav", ".mp3")
            subprocess.run(
                ["ffmpeg", "-y", "-i", wav_path, "-codec:a", "libmp3lame", "-b:a", "96k", mp3_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with open(mp3_path, "rb") as mf:
                audio_bytes = mf.read()
            ext, mime = "mp3", "audio/mpeg"
        except Exception:
            pass

        public_url = upload_storage_bytes(f"daily/{hk_today}.{ext}", audio_bytes, mime)
        ep_record = {
            "episode_date": hk_today,
            "title": str(script_data.get("title") or f"PedsReels Morning Briefing ({hk_today})"),
            "audio_url": f"{public_url}?t={int(time.time())}",
            "transcript": turns,
            "pmids": [p["pmid"] for p in top_papers],
        }
        http_json(
            f"{SUPABASE_URL}/rest/v1/daily_podcasts",
            method="POST",
            headers=supabase_headers({
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates",
            }),
            payload=ep_record,
        )
        print(f"[podcast] Uploaded 2-host studio morning episode ({ext.upper()}): {ep_record['title']}")
    except Exception as e:
        print(f"[podcast] Morning podcast skipped: {e}")


def main():
    existing = get_existing_pmids()
    print(f"Existing papers in database: {len(existing)}")
    newly_saved = []

    for category, query in QUERIES:
        total_pool, all_pmids = search_pubmed(query)
        unseen_pmids = [p for p in all_pmids if p not in existing]
        print(f"[{category}] High-impact 3-year PubMed pool: {total_pool} total | {len(unseen_pmids)} unseen")

        random.shuffle(unseen_pmids)
        candidate_pmids = unseen_pmids[: MAX_PER_CATEGORY + 22]
        articles = fetch_pubmed_xml(candidate_pmids)
        added = 0

        for art in articles:
            if added >= MAX_PER_CATEGORY:
                break
            if art["pmid"] in existing:
                continue
            try:
                summary = summarize_with_gemini(art, category)
                clin_score = int(summary.get("clinical_relevance_score") or 8)
                if clin_score < MIN_CLINICAL_SCORE:
                    print(f"[{category}] Rejected low-yield paper ({clin_score}/10): PMID {art['pmid']}")
                    existing.add(art["pmid"])
                    time.sleep(4)
                    continue

                verified_va, va_ok = double_check_visual_abstract(art, summary.get("visual_abstract"))
                fig_url, fig_caption = fetch_and_verify_pmc_figure(art)
                refs = fetch_verified_refs(art["pmid"])

                raw_tags = summary.get("tags") or []
                clean_tags = [str(t).lstrip("#").strip() for t in raw_tags if str(t).strip()][:5]
                bullets = [str(b).strip() for b in (summary.get("key_bullets") or []) if str(b).strip()][:4]

                clean_art = {k: v for k, v in art.items() if k != "pub_types"}
                record = {
                    **clean_art,
                    "category": category,
                    "impact_tier": str(summary.get("impact_tier") or "High-Impact Clinical Study").strip(),
                    "clinical_score": clin_score,
                    "topic_folder": str(summary.get("topic_folder") or "General Pediatrics").strip(),
                    "hook": str(summary.get("hook") or art["title"]).strip(),
                    "key_bullets": bullets,
                    "evidence_badge": str(summary.get("evidence_badge") or "Clinical Study").strip(),
                    "tags": clean_tags,
                    "deep_dive_markdown": normalize_markdown(summary.get("deep_dive_markdown")),
                    "exam_qa": summary.get("exam_qa") if isinstance(summary.get("exam_qa"), list) else [],
                    "verified_references": refs,
                    "visual_abstract": verified_va,
                    "figure_url": fig_url,
                    "figure_caption": fig_caption,
                    "visual_verified": bool(va_ok or fig_url),
                }
                upsert_reel(record)
                existing.add(art["pmid"])
                newly_saved.append(record)
                added += 1
                fig_note = " + Verified PMC Figure" if fig_url else ""
                print(f"[{category}] Saved {added}/{MAX_PER_CATEGORY} (Score {clin_score}/10{fig_note}): PMID {art['pmid']} ({art['journal']})")
                time.sleep(7)
            except Exception as e:
                print(f"[{category}] Skipped PMID {art['pmid']}: {e}")
                time.sleep(5)

    generate_morning_podcast(newly_saved)


if __name__ == "__main__":
    main()
