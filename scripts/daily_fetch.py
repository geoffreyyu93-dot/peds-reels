import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SUPABASE_URL = os.environ["SUPABASE_URL"].strip().rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()
GEMINI_KEY = os.environ["GEMINI_API_KEY"].strip()
MAX_PER_CATEGORY = int(os.environ.get("MAX_PER_CATEGORY", "15"))

USER_AGENT = "PedsReelsClinical/1.0 (Personal Pediatric Literature Summarizer)"

PEDS_POPULATION = (
    '("Child"[Mesh] OR "Adolescent"[Mesh] OR "Infant"[Mesh] OR '
    "pediatric*[tiab] OR paediatric*[tiab] OR child*[tiab] OR "
    "adolescen*[tiab] OR infant*[tiab] OR neonat*[tiab])"
)

CLINICAL_STUDY_TYPES_ENDO = (
    '("Practice Guideline"[pt] OR "Guideline"[pt] OR "Consensus Development Conference"[pt] OR '
    '"Randomized Controlled Trial"[pt] OR "Clinical Trial"[pt] OR "Multicenter Study"[pt] OR '
    '"Systematic Review"[pt] OR "Meta-Analysis"[pt] OR "Observational Study"[pt] OR "Review"[pt])'
)

CLINICAL_STUDY_TYPES_GP = (
    '("Practice Guideline"[pt] OR "Guideline"[pt] OR "Consensus Development Conference"[pt] OR '
    '"Randomized Controlled Trial"[pt] OR "Clinical Trial"[pt] OR "Multicenter Study"[pt] OR '
    '"Systematic Review"[pt] OR "Meta-Analysis"[pt] OR "Observational Study"[pt])'
)

NOISE_FILTER = (
    'NOT ("Case Reports"[pt] OR "Letter"[pt] OR "Editorial"[pt] OR '
    '"Comment"[pt] OR "Published Erratum"[pt]) '
    'NOT ("Animals"[Mesh] NOT "Humans"[Mesh])'
)

# peds_endo runs first so pediatric endocrine trials in NEJM/Lancet/JAMA/BMJ stay in peds_endo
QUERIES = [
    (
        "peds_endo",
        "("
        '  ("Horm Res Paediatr"[Journal] OR "Pediatr Diabetes"[Journal] OR '
        '   "J Pediatr Endocrinol Metab"[Journal] OR "Ann Pediatr Endocrinol Metab"[Journal] OR '
        '   "Pediatr Obes"[Journal]) '
        "  OR "
        '  (("J Clin Endocrinol Metab"[Journal] OR "Lancet Diabetes Endocrinol"[Journal] OR '
        '    "Nat Rev Endocrinol"[Journal] OR "Endocr Rev"[Journal] OR '
        '    "Eur J Endocrinol"[Journal] OR "Clin Endocrinol (Oxf)"[Journal] OR '
        '    "Endocr Pract"[Journal] OR "Diabetes Care"[Journal] OR '
        '    "Diabetologia"[Journal] OR "Diabetes Obes Metab"[Journal] OR '
        '    "Thyroid"[Journal] OR "J Bone Miner Res"[Journal] OR "Bone"[Journal]) '
        f"   AND {PEDS_POPULATION}) "
        "  OR "
        '  (("N Engl J Med"[Journal] OR "Lancet"[Journal] OR "JAMA"[Journal] OR "BMJ"[Journal]) '
        f"   AND {PEDS_POPULATION} "
        '   AND ("Endocrine System Diseases"[Mesh] OR "Diabetes Mellitus"[Mesh] OR '
        '        "Growth Disorders"[Mesh] OR "Thyroid Diseases"[Mesh] OR "Puberty"[Mesh] OR '
        '        "Adrenal Gland Diseases"[Mesh] OR "Bone Diseases, Metabolic"[Mesh] OR '
        '        "Pediatric Obesity"[Mesh] OR diabetes[tiab] OR insulin[tiab] OR '
        '        thyroid[tiab] OR puberty[tiab] OR "growth hormone"[tiab] OR adrenal[tiab]))'
        f") AND {CLINICAL_STUDY_TYPES_ENDO} {NOISE_FILTER}",
    ),
    (
        "gen_peds",
        "("
        '  ("Pediatrics"[Journal] OR "JAMA Pediatr"[Journal] OR '
        '   "Lancet Child Adolesc Health"[Journal] OR "Arch Dis Child"[Journal] OR '
        '   "J Pediatr"[Journal] OR "Eur J Pediatr"[Journal] OR '
        '   "Acta Paediatr"[Journal] OR "Pediatr Res"[Journal] OR '
        '   "Acad Pediatr"[Journal] OR "BMC Pediatr"[Journal] OR '
        '   "Pediatr Infect Dis J"[Journal] OR "Pediatr Crit Care Med"[Journal] OR '
        '   "J Pediatr Gastroenterol Nutr"[Journal] OR "Pediatr Pulmonol"[Journal]) '
        "  OR "
        '  (("N Engl J Med"[Journal] OR "Lancet"[Journal] OR "JAMA"[Journal] OR '
        '    "BMJ"[Journal] OR "Cochrane Database Syst Rev"[Journal]) '
        f"   AND {PEDS_POPULATION})"
        f") AND {CLINICAL_STUDY_TYPES_GP} {NOISE_FILTER}",
    ),
]


def supabase_headers(extra=None):
    hdrs = {"apikey": SUPABASE_KEY}
    if SUPABASE_KEY.startswith("eyJ"):
        hdrs["Authorization"] = f"Bearer {SUPABASE_KEY}"
    if extra:
        hdrs.update(extra)
    return hdrs


def http_json(url, method="GET", headers=None, payload=None, timeout=45):
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        print(f"HTTP {e.code} on {url.split('?')[0]}: {err_body[:400]}")
        raise


def get_existing_pmids():
    """Paginates past Supabase's 1,000-row per-request limit."""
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
    """Fetches up to 5,000 PMIDs across the full 3-year window (1,095 days)."""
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

        abs_parts = []
        for elem in art.findall(".//Abstract/AbstractText"):
            label = elem.attrib.get("Label")
            txt = "".join(elem.itertext()).strip()
            if txt:
                abs_parts.append(f"{label}: {txt}" if label else txt)
        abstract = "\n".join(abs_parts).strip()

        if not pmid or not title or len(abstract) < 140:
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
        })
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


def summarize_with_gemini(article, category):
    folder_options = (
        "General Pediatrics, Infectious Disease, Neonatology, Respiratory & Allergy, "
        "Neurology & Development, Acute & Emergency Peds, GI & Nutrition"
        if category == "gen_peds"
        else "Diabetes & DKA, Growth & Puberty, Thyroid, Adrenal & DSD, Bone & Calcium, Obesity & Lipids"
    )
    prompt = f"""You are a senior pediatric clinical educator. Summarize STRICTLY from the provided abstract. Never invent statistics, dosing, or claims not present in the abstract.
Return valid JSON with these exact keys:
- "topic_folder": choose ONE best fit from [{folder_options}]
- "hook": 1 punchy sentence clinical takeaway (max 25 words)
- "key_bullets": array of 3 concise clinical practice bullets (max 24 words each)
- "evidence_badge": short label e.g. "RCT • n=412" or "2025 Guideline" or "Systematic Review"
- "tags": array of 2-4 short clinical tags without #
- "deep_dive_markdown": single plain-text string with 3 clear headings: PICO Breakdown, Key Numbers & Outcomes, Clinical Caveats & Limitations
- "exam_qa": array of 2 items:
  1) {{"type":"mcq","question":"board-style vignette based strictly on this paper","options":["A. ...","B. ...","C. ...","D. ..."],"answer":"A","rationale":"1-2 sentences"}}
  2) {{"type":"qa","question":"rapid-fire clinical recall question","answer":"concise answer","rationale":"1 sentence"}}

TITLE: {article['title']}
JOURNAL: {article['journal']} ({article['pub_date']})
ABSTRACT:
{article['raw_abstract']}
"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    for attempt in range(3):
        try:
            res = http_json(
                url,
                method="POST",
                headers={"Content-Type": "application/json"},
                payload=payload,
                timeout=60,
            )
            raw = res["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 2:
                wait_s = 15 * (attempt + 1)
                print(f"Temporary Gemini error ({e.code}), waiting {wait_s}s before retry...")
                time.sleep(wait_s)
            else:
                raise


def upsert_reel(record):
    url = f"{SUPABASE_URL}/rest/v1/reels"
    headers = supabase_headers({
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates",
    })
    http_json(url, method="POST", headers=headers, payload=record)


def main():
    existing = get_existing_pmids()
    print(f"Existing papers in database: {len(existing)}")

    for category, query in QUERIES:
        total_pool, all_pmids = search_pubmed(query)
        unseen_pmids = [p for p in all_pmids if p not in existing]
        print(f"[{category}] 3-year PubMed pool: {total_pool} total | {len(unseen_pmids)} unseen")

        random.shuffle(unseen_pmids)
        candidate_pmids = unseen_pmids[: MAX_PER_CATEGORY + 12]
        articles = fetch_pubmed_xml(candidate_pmids)
        added = 0

        for art in articles:
            if added >= MAX_PER_CATEGORY:
                break
            if art["pmid"] in existing:
                continue
            try:
                summary = summarize_with_gemini(art, category)
                refs = fetch_verified_refs(art["pmid"])
                raw_tags = summary.get("tags") or []
                clean_tags = [str(t).lstrip("#").strip() for t in raw_tags if str(t).strip()][:5]
                bullets = [str(b).strip() for b in (summary.get("key_bullets") or []) if str(b).strip()][:4]

                record = {
                    **art,
                    "category": category,
                    "topic_folder": str(summary.get("topic_folder") or "General Pediatrics").strip(),
                    "hook": str(summary.get("hook") or art["title"]).strip(),
                    "key_bullets": bullets,
                    "evidence_badge": str(summary.get("evidence_badge") or "Clinical Study").strip(),
                    "tags": clean_tags,
                    "deep_dive_markdown": normalize_markdown(summary.get("deep_dive_markdown")),
                    "exam_qa": summary.get("exam_qa") if isinstance(summary.get("exam_qa"), list) else [],
                    "verified_references": refs,
                }
                upsert_reel(record)
                existing.add(art["pmid"])
                added += 1
                print(f"[{category}] Saved {added}/{MAX_PER_CATEGORY}: PMID {art['pmid']} ({art['journal']})")
                time.sleep(10)
            except Exception as e:
                print(f"[{category}] Skipped PMID {art['pmid']}: {e}")
                time.sleep(5)


if __name__ == "__main__":
    main()
