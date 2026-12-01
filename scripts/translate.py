"""Traduction FR → EN du guide Bilan Carbone®, paragraphe par paragraphe.

Principe : on compare l'ancienne et la nouvelle version FR d'une page, paragraphe par
paragraphe (blocs séparés par une ligne vide, titres compris). Seuls les paragraphes
ajoutés ou modifiés sont traduits ; les paragraphes supprimés en FR sont supprimés en EN ;
tout le reste de la page EN (y compris les retouches manuelles) est conservé.

Le paragraphe EN correspondant à un paragraphe FR est retrouvé par sa position : chaque
page EN doit donc avoir le même nombre de paragraphes que la page FR. Si ce n'est pas le
cas, la page n'est pas modifiée et un avertissement est affiché dans GitHub Actions.

Les traductions suivent le glossaire officiel (classeur Glossaire*.xlsx du repo central,
inclus dans les consignes ; nécessite openpyxl).

Post-traitement appliqué à chaque page EN écrite :
- les images FR sont remplacées par leur version EN (table images du repo central) ;
- les liens externes FR sont remplacés par leur équivalent EN (table liens du repo central) ;
- les lignes « 🌐 English version of this image » sont supprimées.

Les tables de référence (glossaire, liens, images) sont centralisées dans le repo
public docs-de-reference-traduction, lu via REFS_DIR, avec DOC = slug du document à
traduire (ex. methode-bilan-carbone) :
- glossaire : classeur Glossaire*.xlsx à la racine de REFS_DIR (dernier nom horodaté),
  onglet unique « Glossaire » ; ou glossaire/<DOC>.csv ;
- liens : liens/<DOC>.md (tableau markdown, éditable sur GitHub), sinon liens/<DOC>.csv,
  sinon liens-en.md / liens-en.csv à la racine de REFS_DIR ;
- images : images/<DOC>.md (tableau markdown), sinon images/<DOC>.json, sinon
  images-en.md / images-en.json à la racine de REFS_DIR.
REFS_DIR est obligatoire : aucune table n'est lue dans ce repo.

Table des liens (liens/<DOC>.md dans docs-de-reference-traduction, colonnes fr, en, Statut, pages) :
- format markdown (tableau) ou CSV : séparateur « ; », UTF-8 avec BOM (le script lit aussi
  un CSV à virgules et un CSV réenregistré par Excel en Windows-1252) ;
- en markdown, les cellules fr/en sont des liens cliquables « [titre](url) » (seul le
  titre s'affiche, en bleu cliquable ; colonne en sans équivalent EN :
  « [**Version anglaise**](url FR) ») — l'URL extraite du lien sert au matching, le titre
  est conservé à la réécriture ; l'ancien format « **titre**<br>url » est accepté à la
  lecture et converti en lien cliquable à l'écriture ;
- colonne Statut (« commentaire » en CSV) : FR (colonne EN encore en français, défaut),
  EN - Validé, EN - À valider ;
- colonne « identique ? » (CSV uniquement) : formule Excel =SI(A=B;…) écrite par
  --inventaire-liens, ignorée à la lecture ;
- une ligne par lien externe des pages FR ; colonne en = fr tant qu'il n'y a pas d'équivalent ;
- une URL fr terminée par * est un préfixe : « https://x.org/fr/* » → « https://x.org/en/* » ;
- les liens vers le guide lui-même (bilancarbone-methode.com, espaces app.gitbook.com) n'y
  figurent pas : GitBook les gère déjà dans chaque langue ;
- `python scripts/translate.py --inventaire-liens` ajoute les nouveaux liens FR à la table
  (colonne en = fr) et met à jour la colonne pages, sans toucher aux équivalents saisis.
  La table écrite est liens/<DOC>.md (ou le format du fichier existant) dans REFS_DIR.
  Quand une des tables change dans docs-de-reference-traduction, elle est réappliquée à
  toutes les pages EN (REAPPLY=1, ou relance manuelle du workflow).

Variables d'environnement :
- FILES             chemins des pages FR à traiter (séparés par des espaces)
- BASE_REF          commit FR de référence pour la comparaison (défaut : HEAD~1)
- REAPPLY=1         réapplique les tables images/liens à toutes les pages EN existantes
- ANTHROPIC_API_KEY clé API (inutile en DRY_RUN)
- DRY_RUN=1         n'appelle pas l'API : les traductions sont remplacées par « [EN] <texte FR> »
- FR_DIR / EN_DIR   dossiers des deux branches (défaut : fr / en)
- REFS_DIR          dossier du checkout de docs-de-reference-traduction (obligatoire ; défaut : references)
- DOC               slug du document à traduire (défaut : nom du dossier courant)
- REFS_BASE_REF     commit de référence des tables dans REFS_DIR (défaut : HEAD~1)
"""

import csv
import difflib
import html
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import unicodedata
import urllib.parse

MODEL = "claude-opus-5"
FR_DIR = pathlib.Path(os.environ.get("FR_DIR", "fr"))
EN_DIR = pathlib.Path(os.environ.get("EN_DIR", "en"))
BASE_REF = os.environ.get("BASE_REF") or "HEAD~1"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
REAPPLY = os.environ.get("REAPPLY") == "1"
SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
# Tables de référence centralisées dans le repo public docs-de-reference-traduction (REFS_DIR,
# obligatoire : aucune table n'est lue dans ce repo) :
# - glossaire : classeur Glossaire*.xlsx à la racine (onglet unique « Glossaire »),
#   ou glossaire/<DOC>.csv ; colonnes FR/EN ("Title"/"Translated title" ou fr/en)
# - liens : liens/<DOC>.md (tableau markdown), sinon liens/<DOC>.csv, sinon liens-en.* à la racine
# - images : images/<DOC>.md (tableau markdown), sinon images/<DOC>.json, sinon images-en.* à la racine
REFS_DIR = pathlib.Path(os.environ.get("REFS_DIR", "references"))
DOC = os.environ.get("DOC") or pathlib.Path.cwd().name  # ex. methode-bilan-carbone
REFS_BASE_REF = os.environ.get("REFS_BASE_REF") or "HEAD~1"  # référence des tables dans REFS_DIR


def first_existing(*paths):
    for p in paths:
        if p.exists():
            return p
    return None


def require(path, what):
    if path is None or not path.exists():
        raise RuntimeError(
            f"{what} introuvable dans REFS_DIR={REFS_DIR} : cloner "
            "https://github.com/ABC-TransitionBasCarbone/docs-de-reference-traduction.git "
            "et lancer avec REFS_DIR=<chemin du clone>"
        )
    return path


def find_glossary():
    central_csv = REFS_DIR / "glossaire" / f"{DOC}.csv"
    if central_csv.exists():
        return central_csv
    xlsx = sorted(REFS_DIR.glob("Glossaire*.xlsx"))  # nom horodaté : le dernier = le plus récent
    return xlsx[-1] if xlsx else None


GLOSSARY_FILE = require(find_glossary(), "glossaire (Glossaire*.xlsx ou glossaire/<DOC>.csv)")
IMAGES_FILE = require(
    first_existing(REFS_DIR / "images" / f"{DOC}.md", REFS_DIR / "images" / f"{DOC}.json",
                   REFS_DIR / "images-en.md", REFS_DIR / "images-en.json"),
    "table images (images/<DOC>.md ou images-en.json)",
)
LINKS_FILE_PATH = require(
    first_existing(REFS_DIR / "liens" / f"{DOC}.md", REFS_DIR / "liens" / f"{DOC}.csv",
                   REFS_DIR / "liens-en.md", REFS_DIR / "liens-en.csv"),
    "table liens (liens/<DOC>.md ou liens-en.csv)",
)
# Pour comparer l'ancienne table de liens lors d'une réapplication : le dépôt git qui
# contient la table et son chemin relatif dans ce dépôt.
LINKS_REPO_DIR = REFS_DIR
LINKS_REL = next(
    p.relative_to(REFS_DIR).as_posix()
    for p in (REFS_DIR / "liens" / f"{DOC}.md", REFS_DIR / "liens" / f"{DOC}.csv",
              REFS_DIR / "liens-en.md", REFS_DIR / "liens-en.csv")
    if p.exists()
)
LINKS_FILE = LINKS_REL  # chemin relatif, utilisé dans les messages

# Documents de travail internes, hors GitBook : jamais traduits ni modifiés.
INTERNAL_DOCS = {
    "COHERENCE-METHODO-GLOSSAIRE.md",
    "PROPOSITION-AJOUTS-GLOSSAIRE.md",
    "TUTO-NOUVEAU-GITBOOK.md",
}
# Pages jamais traduites automatiquement.
EXCLUDED = INTERNAL_DOCS | {
    "annexes/glossaire.md",  # EN réorganisé par ordre alphabétique anglais : maintenu à la main
}

SYSTEM = """Tu es traducteur technique français → anglais pour la documentation
de l'Association pour la transition Bas Carbone (ABC) — méthode Bilan Carbone®.

Règles impératives :
- Traduis uniquement le texte visible. Ne traduis jamais l'intérieur des blocs de code.
- Préserve exactement la syntaxe GitBook : {% hint %}, {% tabs %}, {% details %}, tableaux, cards, liens.
- Copie les balises <figure>, <img ...> et tout emoji exactement tels quels.
- Conserve la même structure de titres (même nombre de #).
- Conserve exactement le découpage en paragraphes : autant de blocs séparés par une ligne vide que dans le texte source.
- "Bilan Carbone®" ne se traduit pas. Conserve aussi les sigles : ADEME, ABC, CSRD, GHG, ISO.
- "GES" se traduit par "GHG", sauf quand il fait partie d'un sigle composé comme "BEGES-r" (à conserver tel quel).
- Si le fichier est SUMMARY.md, traduis uniquement les titres affichés, jamais les chemins entre parenthèses.
- Réponds uniquement avec le contenu traduit, sans commentaire ni balise supplémentaire."""


def glossary_pairs_csv(path):
    """CSV : colonnes en,fr (glossaire/<DOC>.csv)."""
    pairs = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            fr, en = (row.get("fr") or "").strip(), (row.get("en") or "").strip()
            if fr and en:
                pairs.append((fr, en))
    return pairs


def glossary_pairs_xlsx(path):
    """Classeur Glossaire*.xlsx du repo central : onglet unique « Glossaire » (obligatoire) ;
    colonnes FR/EN repérées par leur en-tête ("Title"/"Translated title", ou fr/en).
    Nécessite openpyxl (installé par le workflow)."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "Glossaire" not in wb.sheetnames:
        raise RuntimeError(f"onglet « Glossaire » introuvable dans {path.name} : {wb.sheetnames}")
    ws = wb["Glossaire"]
    it = ws.iter_rows(values_only=True)
    header = [str(c).strip().lower() if c else "" for c in (next(it, None) or ())]
    cols = {name: i for i, name in enumerate(header) if name}
    fr_i = next((cols[k] for k in ("fr", "title", "français", "french") if k in cols), None)
    en_i = next((cols[k] for k in ("en", "translated title", "english", "traduction en") if k in cols), None)
    if fr_i is None or en_i is None:
        raise RuntimeError(f"colonnes FR/EN introuvables dans {path.name} (onglet {ws.title}) : {header[:8]}")
    pairs = []
    for r in it:
        fr = str(r[fr_i]).strip() if r[fr_i] else ""
        en = str(r[en_i]).strip() if r[en_i] else ""
        if fr and en:
            pairs.append((fr, en))
    return pairs


def load_glossary():
    """Glossaire officiel FR → EN (Glossaire*.xlsx ou glossaire/<DOC>.csv du repo central)."""
    path = GLOSSARY_FILE
    if not path.exists():
        return ""
    pairs = (
        glossary_pairs_xlsx(path)
        if path.suffix == ".xlsx"
        else glossary_pairs_csv(path)
    )
    if not pairs:
        return ""
    return (
        "\n\nGlossaire officiel de la méthode (FR → EN). Quand un de ces termes apparaît, "
        "utilise obligatoirement la traduction indiquée, en adaptant seulement le nombre, "
        "la casse ou l'article à la phrase. Pour les termes absents du glossaire, reste "
        "cohérent avec ces choix.\n" + "\n".join(f"- {fr} → {en}" for fr, en in pairs)
    )


SYSTEM += load_glossary()

HEADING_RE = re.compile(r"^#{1,6}\s")
LINK_PARA_RE = re.compile(r"🌐.*English version", re.S)
# Références d'images : <img src="…">, ![](<…>) et ![](…). Le nom peut contenir
# espaces et parenthèses (« Criteres (2).jpg ») dans les deux premières formes.
IMG_REF_RES = [
    re.compile(r'(src=")([^"]*\.gitbook/assets/)([^"]+)(?=")'),
    re.compile(r"(\]\(<)([^<>]*\.gitbook/assets/)([^<>]+)(?=>)"),
    re.compile(r"(\]\()([^<\s)]*\.gitbook/assets/)([^\s)]+)(?=[\s)])"),
]
PARA_SEP_RE = re.compile(r"\n[ \t]*\n+")

_client = None
warnings = []
blocking = []  # problèmes qui font échouer le run (page non traitée)


def warn(rel_path, message, block=False):
    print(f"::warning file={rel_path}::{message}")
    warnings.append(f"{rel_path} : {message}")
    if block:
        blocking.append(rel_path)


# ---------------------------------------------------------------- découpage

def split_frontmatter(content):
    content = content.replace("\r\n", "\n").lstrip("﻿")  # BOM éventuel
    lines = content.split("\n")
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[: i + 1]), "\n".join(lines[i + 1 :])
    return "", content


def split_paragraphs(body):
    body = body.strip("\n").rstrip()
    if not body.strip():
        return []
    return [p for p in PARA_SEP_RE.split(body)]


def is_link_para(para):
    return bool(LINK_PARA_RE.search(para))


def paragraphs(content):
    """(frontmatter, paragraphes sans les lignes « English version »)."""
    fm, body = split_frontmatter(content)
    return fm, [p for p in split_paragraphs(body) if not is_link_para(p)]


def assemble(fm, paras):
    body = "\n\n".join(paras)
    if fm:
        return f"{fm}\n\n{body}\n"
    return f"{body}\n"


def needs_translation(para):
    """Faux pour les paragraphes sans texte (&#x20;, {% endhint %}, image sans légende…)."""
    text = re.sub(r"\{%.*?%\}", "", para, flags=re.S)
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"&#?\w+;", "", text)
    text = re.sub(r"!?\[[^\]]*\]\([^)]*\)", lambda m: m.group(0).split("](")[0], text)
    return bool(re.search(r"[A-Za-zÀ-ÿ]", text))


# ---------------------------------------------------------------- images EN

def nfc(name):
    # Les noms de fichiers peuvent avoir des accents composés (é) ou décomposés (e + ´)
    return unicodedata.normalize("NFC", name)


# ---------------------------------------------------------------- tableaux markdown

def md_split(line):
    """Cellules d'une ligne de tableau markdown (les « \\| » échappés sont gérés, les
    « <wbr> »/« &#8203; » de césure des longues URL sont retirés)."""
    cells = re.split(r"(?<!\\)\|", line.strip())
    if cells and cells[0] == "":
        cells = cells[1:]
    if cells and cells[-1] == "":
        cells = cells[:-1]
    return [re.sub(r"<wbr>|&#8203;", "", c.strip().replace("\\|", "|")) for c in cells]


def md_table_rows(text):
    """Lignes d'un tableau markdown (en-tête inclus), sans la ligne de séparation."""
    rows = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = md_split(line)
        if cells and all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            continue  # |---|---|
        rows.append(cells)
    return rows


def md_escape(s):
    return s.replace("|", "\\|")


def md_cell(url, cell, label=None):
    r"""Cellule fr/en du tableau liens : lien cliquable « [titre](url) » (seul le titre
    s'affiche, en bleu cliquable). Cellule d'origine conservée si c'est déjà un lien ;
    ancien format « **titre**<br>url » converti (le titre devient le libellé du lien) ;
    sinon libellé = `label`, à défaut le domaine de l'URL. Les parenthèses de l'URL sont
    échappées (\( \)) pour ne pas casser le lien markdown."""
    if cell and LINK_MD_RE.search(cell):
        return cell
    if cell:
        head = re.split(r"<br\s*/?>", cell, maxsplit=1)[0].strip()
        if head and not re.match(r"https?://", head):  # ancien format « **titre**<br>url »
            label = head
    label = label or (urllib.parse.urlparse(url).netloc if url else "")
    url = md_escape(url).replace("(", "\\(").replace(")", "\\)")
    return f"[{md_escape(label)}]({url})" if label else url


def load_image_map():
    """Correspondance image FR → image EN : tableau markdown (images/<DOC>.md) ou JSON."""
    path = IMAGES_FILE
    if not path.exists():
        return {}
    if path.suffix == ".md":
        rows = md_table_rows(path.read_text(encoding="utf-8"))
        if rows and "fr" in rows[0][0].lower():  # ligne d'en-tête
            rows = rows[1:]
        data = {r[0]: r[1] for r in rows if len(r) >= 2 and r[0] and r[1]}
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        data = {k: v for k, v in data.items() if not k.startswith("_")}
    return {nfc(k): v for k, v in data.items()}


IMAGE_MAP = load_image_map()


def apply_image_map(text):
    def repl(m):
        prefix, folder, name = m.groups()
        decoded = nfc(urllib.parse.unquote(html.unescape(name)))
        target = IMAGE_MAP.get(decoded)
        return f"{prefix}{folder}{target}" if target else m.group(0)

    for regex in IMG_REF_RES:
        text = regex.sub(repl, text)
    return text


# ---------------------------------------------------------------- liens externes EN

# URL dans du markdown : s'arrête aux espaces, guillemets, chevrons, parenthèses et
# crochets, sauf s'ils sont échappés par GitBook (« \( », « \& »… et « \[…] », dont le
# crochet fermant n'est pas échappé, ex. liens Canva « utm_content=DA\[%E2%80%A6]m_… »).
URL_RE = re.compile(r"https?://(?:\\\[[^\]\s]*\]|\\.|[^\s<>\"'`()\[\]\\])+")
# Ponctuation collée à la fin d'une URL nue (« voir https://x.org. »)
URL_TRAILING_RE = re.compile(r"(?:[.,;:!?*»]|&#x20;)+$")
# Liens vers le guide lui-même : gérés par GitBook dans chaque langue, hors table.
GUIDE_URL_RE = re.compile(r"^https?://((www\.)?bilancarbone-methode\.com|app\.gitbook\.com)(/|$)")
LINK_COLUMNS = ["fr", "en", "commentaire", "pages"]
# Colonne calculée par Excel (formule en français), ignorée à la lecture.
STATUS_COLUMN = "identique ?"
STATUS_FORMULA = '=SI(A{n}=B{n};"Identique";"Différent")'
LINKS_DELIMITER = ";"  # séparateur attendu par Excel en français
PAGES_SEP = ", "       # séparateur des pages dans la colonne pages


def url_key(raw):
    """URL telle qu'écrite dans la table : sans échappements markdown ni entités HTML."""
    return html.unescape(re.sub(r"\\(.)", r"\1", raw))


def split_url(raw):
    """(URL, ponctuation de fin à laisser en place)."""
    m = URL_TRAILING_RE.search(raw)
    return (raw[: m.start()], raw[m.start():]) if m else (raw, "")


def external_urls(text):
    """URL externes (hors guide) d'un texte, sous leur forme de table."""
    urls = (url_key(split_url(m.group(0))[0]) for m in URL_RE.finditer(text))
    return [u for u in urls if not GUIDE_URL_RE.match(u)]


LINK_MD_RE = re.compile(r"\]\(((?:[^()\\]|\\.)*)\)")


def cell_url(cell):
    """URL d'une cellule fr/en du tableau markdown : dernier lien « [texte](url) » ;
    à défaut, dernier URL nue (rétrocompat « **titre**<br>url »)."""
    links = LINK_MD_RE.findall(cell)
    if links:
        return re.sub(r"\\(.)", r"\1", links[-1])
    urls = re.findall(r"https?://[^\s<>|]+", cell)
    return urls[-1] if urls else ""


def read_link_rows_md(text):
    """Tableau markdown : en-têtes fr/en/Statut/pages (« statut » = alias interne de
    « commentaire »). Cellules fr/en : « [titre](url) » (ancien format « **titre**<br>url »
    accepté) — l'URL extraite sert au matching, la cellule d'origine est conservée
    (_cell_fr/_cell_en) pour la réécriture."""
    rows = md_table_rows(text)
    if not rows:
        return []
    header = [{"statut": "commentaire"}.get(h.lower(), h.lower()) for h in rows[0]]
    idx = {c: header.index(c) for c in LINK_COLUMNS if c in header}
    result = []
    for r in rows[1:]:
        raw = {c: (r[i] if i < len(r) else "") for c, i in idx.items()}
        if not cell_url(raw.get("fr") or ""):
            continue  # ligne sans URL FR : inutile
        row = {c: (raw.get(c) or "").strip() for c in LINK_COLUMNS}
        row["fr"], row["_cell_fr"] = cell_url(raw["fr"]), raw["fr"].strip()
        row["en"], row["_cell_en"] = cell_url(raw.get("en") or ""), (raw.get("en") or "").strip()
        result.append(row)
    return result


def read_link_rows(text):
    text = text.lstrip("﻿")  # BOM éventuel
    if text.lstrip().startswith("|"):  # tableau markdown
        return read_link_rows_md(text)
    header = text.split("\n", 1)[0]
    delimiter = ";" if header.count(";") >= header.count(",") else ","
    return [
        {c: (row.get(c) or "").strip() for c in LINK_COLUMNS}
        for row in csv.DictReader(io.StringIO(text), delimiter=delimiter)
        if (row.get("fr") or "").strip()
    ]


class LinkMap:
    """Correspondances FR → EN, exactes ou par préfixe (URL terminée par *)."""

    def __init__(self, pairs=()):
        self.exact, self.prefixes = {}, []
        for fr, en in pairs:
            self.add(fr, en)

    def add(self, fr, en):
        en = en or fr
        if fr.endswith("*"):
            self.prefixes.append((fr[:-1], en.rstrip("*")))
            self.prefixes.sort(key=lambda p: -len(p[0]))  # préfixe le plus long d'abord
        else:
            self.exact[fr] = en

    def covers(self, url):
        return url in self.exact or any(url.startswith(p) for p, _ in self.prefixes)

    def lookup(self, url):
        if url in self.exact:
            return self.exact[url]
        for prefix, target in self.prefixes:
            if url.startswith(prefix):
                return target + url[len(prefix):]
        return None

    def apply(self, text):
        def repl(m):
            raw, trailing = split_url(m.group(0))
            target = self.lookup(url_key(raw))
            if target is None or target == url_key(raw):
                return m.group(0)
            return target + trailing

        return URL_RE.sub(repl, text)


def load_link_rows():
    path = LINKS_FILE_PATH
    if not path.exists():
        return []
    if path.suffix == ".md":
        return read_link_rows_md(path.read_text(encoding="utf-8"))
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:  # réenregistré par Excel au format « CSV (point-virgule) »
        text = data.decode("cp1252")
    return read_link_rows(text)


LINK_ROWS = load_link_rows()
LINK_MAP = LinkMap((r["fr"], r["en"]) for r in LINK_ROWS)


def reapply_link_map():
    """Table de liens pour la réapplication à toutes les pages EN : en plus des
    correspondances FR → EN, un équivalent EN modifié dans la table (ancien EN → nouvel
    EN) est aussi remplacé dans les pages où l'ancien avait déjà été appliqué."""
    link_map = LinkMap((r["fr"], r["en"]) for r in LINK_ROWS)
    old_text = git_show(REFS_BASE_REF, LINKS_REL, cwd=LINKS_REPO_DIR)
    if old_text:
        new_en = {r["fr"]: r["en"] or r["fr"] for r in LINK_ROWS}
        for row in read_link_rows(old_text):
            old_en = row["en"] or row["fr"]
            target = new_en.get(row["fr"])
            if target and old_en != target and not link_map.covers(old_en.rstrip("*")):
                link_map.add(old_en, target)
    return link_map


# Ligne « 🌐 English version of this image » avec la ligne vide qui la précède.
LINK_LINE_RE = re.compile(r"\n[ \t]*\n[^\n]*🌐[^\n]*English version[^\n]*(?=\n|$)")


def postprocess(content, link_map=None):
    """Modifie uniquement les chemins d'images, les liens externes et les lignes
    « English version », sans toucher au reste de la mise en forme."""
    content = content.replace("\r\n", "\n")
    content = (link_map or LINK_MAP).apply(apply_image_map(content))
    return LINK_LINE_RE.sub("", content)


# ---------------------------------------------------------------- appels API

def client():
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    return _client


def claude(prompt, source, max_tokens=16000):
    if DRY_RUN:
        return f"[EN] {source}"
    with client().messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        # Consignes + glossaire identiques à chaque appel : mis en cache pour la durée du run
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        response = stream.get_final_message()
    if response.stop_reason == "max_tokens":
        raise RuntimeError("réponse tronquée (max_tokens atteint)")
    if response.stop_reason == "refusal":
        raise RuntimeError("requête refusée par le modèle")
    return "".join(b.text for b in response.content if b.type == "text").strip()


def nearest_heading(paras, index):
    for p in reversed(paras[:index]):
        if HEADING_RE.match(p):
            return p
    return None


def translate_para(rel_path, fr_paras, index, en_before):
    para = fr_paras[index]
    if not needs_translation(para):
        return para
    context = []
    heading = nearest_heading(fr_paras, index)
    if heading:
        context.append(f"Section : {heading}")
    if index > 0:
        context.append(f"Paragraphe précédent (FR) :\n{fr_paras[index - 1]}")
    if en_before:
        context.append(f"Paragraphe précédent (traduction EN existante) :\n{en_before}")
    if index + 1 < len(fr_paras):
        context.append(f"Paragraphe suivant (FR) :\n{fr_paras[index + 1]}")
    prompt = (
        f"Page : {rel_path}\n\n<contexte>\nÀ ne pas traduire, uniquement pour comprendre :\n\n"
        + "\n\n".join(context)
        + "\n</contexte>\n\n<source>\n"
        + para
        + "\n</source>\n\nTraduis en anglais le bloc markdown contenu dans <source>. "
        "Réponds uniquement avec sa traduction anglaise : ne recopie pas le texte français, "
        "n'ajoute pas les balises <source>, et ne mets pas de ligne vide si l'original n'en a pas."
    )
    if DRY_RUN:  # « [EN] <texte FR> » : pas de validation possible
        return claude(prompt, para)
    single_block = not PARA_SEP_RE.search(para)
    problem = None
    for attempt in range(2):
        out = claude(prompt if attempt == 0 else prompt + RETRY_NOTE.format(problem=problem), para)
        out = re.sub(r"^\s*</?source>\s*|\s*</?source>\s*$", "", out).strip()
        source = para.strip()
        if source in out and out != source:  # français recopié avant/après la traduction
            out = out.replace(source, "").strip()
        if single_block and PARA_SEP_RE.search(out):
            problem = "ta réponse contenait plusieurs blocs séparés par une ligne vide"
        elif out == source:
            problem = "ta réponse était identique au texte français"
        else:
            return out
    if problem.startswith("ta réponse était identique"):
        # Peut être légitime (noms propres, sigles…) : on garde, mais on le signale
        warn(rel_path, f"paragraphe {index} laissé identique au français, à vérifier")
        return out
    raise RuntimeError(f"paragraphe {index} : traduction invalide ({problem}), page non écrite")


RETRY_NOTE = (
    "\n\nAttention : lors d'une première tentative, {problem}. Réponds uniquement avec "
    "la traduction anglaise du bloc, en un seul bloc."
)


def translate_frontmatter(fm):
    if not fm or not needs_translation(fm):
        return fm
    return claude(
        f"Traduis les valeurs de ce frontmatter YAML en anglais (pas les clés), "
        f"en conservant les délimiteurs --- :\n\n{fm}",
        fm,
        max_tokens=2048,
    )


# ---------------------------------------------------------------- traitement d'une page

def git_show(ref, rel_path, cwd=FR_DIR):
    result = subprocess.run(
        ["git", "show", f"{ref}:{rel_path}"],
        capture_output=True, text=True, encoding="utf-8", cwd=cwd,
    )
    return result.stdout if result.returncode == 0 else None


def translate_new_page(rel_path, new_fr):
    """Nouvelle page : traduction paragraphe par paragraphe, alignement garanti."""
    fm, fr_paras = paragraphs(new_fr)
    en_paras = []
    for i in range(len(fr_paras)):
        en_paras.append(translate_para(rel_path, fr_paras, i, en_paras[-1] if en_paras else None))
    return assemble(translate_frontmatter(fm), en_paras)


def para_key(para):
    """Forme normalisée d'un paragraphe, pour la comparaison uniquement : ignore les
    retouches de mise en forme de GitBook (espaces, &#x20;, balises vides,
    largeur des séparateurs de tableau, images FR renommées ayant la même version EN)."""
    key = apply_image_map(para)
    key = key.replace("&#x20;", " ")
    key = re.sub(r"<(\w+)[^>]*>\s*</\1>", "", key)  # balises vides : <mark></mark>, <p></p>…
    key = re.sub(r"-{3,}", "---", key)
    key = re.sub(r"\s+", " ", key)
    key = re.sub(r" ?(<[^>]+>) ?", r"\1", key)
    key = re.sub(r" ?(\\) ?", r"\1", key)
    return key.strip()


def merge_en(old_paras, en_paras, new_paras):
    """Si chaque nouveau paragraphe FR est la réunion de paragraphes FR consécutifs
    (lignes vides retirées par GitBook), renvoie les paragraphes EN regroupés de la
    même façon ; sinon None."""
    result, cur = [], 0
    for new in new_paras:
        target = para_key(new)
        for k in range(cur + 1, len(old_paras) + 1):
            if para_key("\n".join(old_paras[cur:k])) == target:
                result.append("\n".join(en_paras[cur:k]))
                cur = k
                break
        else:
            return None
    return result if cur == len(old_paras) else None


def update_page(rel_path, old_fr, new_fr, en):
    old_fm, old_paras = paragraphs(old_fr)
    new_fm, new_paras = paragraphs(new_fr)
    en_fm, en_paras = paragraphs(en)

    if len(en_paras) != len(old_paras):
        warn(
            rel_path,
            f"page EN non alignée sur le FR ({len(en_paras)} paragraphes EN pour "
            f"{len(old_paras)} FR) : page non modifiée, à corriger à la main",
            block=True,
        )
        return None

    # Comparaison sur une forme normalisée : les retouches de mise en forme faites par
    # GitBook (espaces de fin, doubles espaces, images renommées) ne déclenchent pas
    # de retraduction.
    old_keys = [para_key(p) for p in old_paras]
    new_keys = [para_key(p) for p in new_paras]
    matcher = difflib.SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
    result = []
    changes = 0
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            result.extend(en_paras[i1:i2])
            continue
        if op == "replace":
            merged = merge_en(old_paras[i1:i2], en_paras[i1:i2], new_paras[j1:j2])
            if merged is not None:  # paragraphes FR recollés par GitBook, texte inchangé
                print(f"  = paragraphes FR {i1}..{i2 - 1} regroupés sans changement de texte")
                result.extend(merged)
                changes += 1
                continue
        if op in ("delete", "replace"):
            print(f"  - suppr./remplacement des paragraphes FR {i1}..{i2 - 1}")
        for j in range(j1, j2):
            print(f"  + traduction du paragraphe {j}")
            result.append(translate_para(rel_path, new_paras, j, result[-1] if result else None))
        changes += max(i2 - i1, j2 - j1)

    fm = translate_frontmatter(new_fm) if new_fm != old_fm else en_fm
    if not changes and fm == en_fm:
        print("  aucun changement de contenu (hors lignes « English version »)")
        return en  # mise en forme d'origine conservée
    return assemble(fm, result)


def process(rel_path):
    fr_path = FR_DIR / rel_path
    en_path = EN_DIR / rel_path
    if not fr_path.exists():
        print(f"[IGNORÉ] {rel_path} : absent côté FR")
        return
    new_fr = fr_path.read_text(encoding="utf-8")
    for url in dict.fromkeys(external_urls(new_fr)):
        if not LINK_MAP.covers(url):
            warn(rel_path, f"lien externe absent de {LINKS_FILE}, laissé tel quel : {url}")

    if not en_path.exists():
        print(f"[NOUVELLE PAGE] {rel_path}")
        en_path.parent.mkdir(parents=True, exist_ok=True)
        en_path.write_text(
            postprocess(translate_new_page(rel_path, new_fr)), encoding="utf-8", newline="\n"
        )
        return

    old_fr = git_show(BASE_REF, rel_path)
    if old_fr is None:
        warn(rel_path, f"aucune version FR à {BASE_REF} pour comparer : page EN non modifiée",
             block=True)
        return

    en = en_path.read_text(encoding="utf-8")
    print(f"[MISE À JOUR] {rel_path}")
    updated = update_page(rel_path, old_fr, new_fr, en)
    if updated is None:
        return
    updated = postprocess(updated)
    if updated != en.replace("\r\n", "\n"):
        en_path.write_text(updated, encoding="utf-8", newline="\n")
        print("  → page EN écrite")


def reapply_tables():
    """Réapplique les tables images/liens à toutes les pages EN existantes (après une
    modification des tables images/liens dans docs-de-reference-traduction)."""
    link_map = reapply_link_map()
    for en_path in sorted(EN_DIR.rglob("*.md")):
        rel_path = en_path.relative_to(EN_DIR).as_posix()
        if rel_path.startswith(".git/") or rel_path in INTERNAL_DOCS:
            continue
        en = en_path.read_text(encoding="utf-8")
        updated = postprocess(en, link_map)
        if updated != en.replace("\r\n", "\n"):
            en_path.write_text(updated, encoding="utf-8", newline="\n")
            print(f"[TABLES] {rel_path} : images/liens mis à jour")


def link_inventory():
    """Met à jour la table des liens (liens/<DOC>.md dans docs-de-reference-traduction)
    à partir des pages FR du dépôt : ajoute les
    nouveaux liens externes (colonne en = fr), recalcule la colonne pages, conserve
    les équivalents et commentaires saisis. Une ligne qui n'est plus utilisée est
    supprimée, sauf si elle a un équivalent EN ou un commentaire."""
    root = SCRIPT_DIR.parent
    rows = {r["fr"]: r for r in LINK_ROWS}
    link_map = LinkMap((r["fr"], r["en"]) for r in LINK_ROWS if r["fr"].endswith("*"))
    pages = {}
    for path in sorted(root.rglob("*.md")):
        rel_path = path.relative_to(root).as_posix()
        if rel_path.startswith(".") or rel_path in INTERNAL_DOCS:
            continue
        for url in external_urls(path.read_text(encoding="utf-8")):
            if url in rows or not link_map.covers(url):  # couvert par un préfixe : pas de ligne
                pages.setdefault(url, set()).add(rel_path)
    for url in pages:
        rows.setdefault(url, {"fr": url, "en": url, "commentaire": "FR", "pages": ""})
    result = []
    for url, row in rows.items():
        row["pages"] = PAGES_SEP.join(sorted(pages.get(url, ())))
        used = row["pages"] or url.endswith("*")
        # « FR » est le statut par défaut : une ligne non utilisée n'est conservée que
        # si elle a un équivalent EN ou un statut explicite (EN - Validé / Proposition…)
        if used or row["en"] not in ("", url) or (row["commentaire"] and row["commentaire"] != "FR"):
            result.append(row)
    result.sort(key=lambda r: (r["pages"].split(PAGES_SEP)[0] if r["pages"] else "~", r["fr"]))
    # Écriture dans le repo central, dans le format du fichier existant (markdown
    # privilégié pour les nouveaux documents : liens/<DOC>.md)
    target = next(
        (p for p in (REFS_DIR / "liens" / f"{DOC}.md", REFS_DIR / "liens" / f"{DOC}.csv",
                     REFS_DIR / "liens-en.md", REFS_DIR / "liens-en.csv") if p.exists()),
        REFS_DIR / "liens" / f"{DOC}.md",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix == ".md":
        lines = [
            f"# Liens externes FR → EN — {DOC}",
            "",
            "Édition : directement sur GitHub (tableau markdown). Cellules fr/en : lien cliquable `[titre](url)` — seul le titre s'affiche, en bleu cliquable (colonne en sans équivalent EN : `[**Version anglaise**](url FR)`). Une URL FR terminée par `*` est un préfixe (`https://x.org/fr/*` → `https://x.org/en/*`).",
            "Statut : `FR` (colonne EN encore en français), `EN - Validé`, `EN - À valider`.",
            "",
            "| fr | en | Statut | pages |",
            "|---|---|---|---|",
        ]
        lines += [
            "| " + " | ".join(
                md_cell(r["fr"], r.get("_cell_fr")) if c == "fr"
                else md_cell(r["en"] or r["fr"], r.get("_cell_en"), "**Version anglaise**") if c == "en"
                else md_escape(r[c])
                for c in LINK_COLUMNS
            ) + " |"
            for r in result
        ]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        with target.open("w", encoding="utf-8-sig", newline="") as f:
            fieldnames = LINK_COLUMNS[:2] + [STATUS_COLUMN] + LINK_COLUMNS[2:]
            writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=LINKS_DELIMITER,
                                    lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for n, row in enumerate(result, start=2):  # ligne 1 = en-têtes
                writer.writerow({**row, STATUS_COLUMN: STATUS_FORMULA.format(n=n)})
    added = len(set(pages) - {r["fr"] for r in LINK_ROWS})
    print(f"{target} : {len(result)} lignes ({added} nouveaux liens)")


def main():
    if "--inventaire-liens" in sys.argv:
        link_inventory()
        return
    files = [f.strip() for f in os.environ.get("FILES", "").split() if f.strip()]
    errors = []
    if REAPPLY:
        reapply_tables()
    for rel_path in files:
        if not rel_path.endswith(".md"):
            continue
        if rel_path in EXCLUDED:
            print(f"[EXCLU] {rel_path}")
            continue
        try:
            process(rel_path)
        except Exception as exc:  # une page en échec ne bloque pas les autres
            print(f"::error file={rel_path}::{exc}")
            errors.append(f"{rel_path} : {exc}")

    if warnings or errors:
        print("\nÀ vérifier :")
        for line in warnings + errors:
            print(f"  - {line}")
    # Échec du run uniquement si une page n'a pas pu être traitée ; les simples
    # avertissements restent visibles dans le résumé du run sans le faire échouer.
    sys.exit(1 if errors or blocking else 0)


if __name__ == "__main__":
    main()
