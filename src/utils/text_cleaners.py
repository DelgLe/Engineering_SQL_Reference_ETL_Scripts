# === Extraction Functions ===
import os
import re

def fix_manufacturing_order(mo_str):
    """
    Strip all characters left of the first comma, then prefix numeric-only manufacturing orders with MO00.
    Returns cleaned manufacturing order and is_valid_mo flag.
    Valid MO: MO00 followed by exactly 6 digits, optionally -digits (e.g., MO00123456 or MO00123456-0005)
    """
    # Handle comma: always take left side
    if ',' in mo_str:
        mo_str = mo_str.split(',', 1)[0].strip()
    # Remove all '/' characters
    mo_str = mo_str.replace('/', '')
    # If value is 6 digits, optionally followed by - and 4 digits, prefix with MO00
    mo_match = re.match(r'^(\d{6})(-\d{4})?$', mo_str)
    if mo_match:
        mo_str = f"MO00{mo_match.group(1)}"
        if mo_match.group(2):
            mo_str += mo_match.group(2)
    # Find first valid MO00 + 6 digits, optionally -digits
    match = re.match(r'MO00\d{6}(-\d+)?', mo_str)
    if match:
        cleaned_mo = match.group(0)
        is_valid = 1
    else:
        cleaned_mo = mo_str
        is_valid = 0
    return cleaned_mo, is_valid


def remove_revision_info(filename):
    """
    Remove revision info from filename (e.g. _REV_X, _REV_-, or _REV_1).
    Example:
        Input:  "106301-2_REV_A.pdf"   Output: "106301-2.pdf"
        Input:  "106301-2_REV_B-SS"    Output: "106301-2-SS"
        Input:  "106301-2_REV_1.pdf"   Output: "106301-2.pdf"
        Input:  "106301-2_REV_2.pdf"   Output: "106301-2.pdf"
        Input:  "106301-2"             Output: "106301-2"
    """
    if not filename:
        return filename
    # Updated pattern to match letters, hyphens, or digits
    return re.sub(r'_REV_[A-Za-z\d-].*$', '', str(filename))

def extract_n_nest(filename):
    """
    Extract N-number pattern (e.g. N001215) from filename.
    Example:
        Input:  "N001630-2_REV_A.pdf"   Output: "N001630"
        Input:  "10630-2_REV_A.pdf"    Output: None
    """
    if not filename:
        return None
    match = re.search(r'N\d{6}', str(filename))
    if match:
        return match.group(0)
    return None

def clean_program_name(filename):
    """
    Clean program name, handling N-numbers and REV patterns.
    Example:
        Input:  "106301-2_REV_A--.pdf"    Output: "106301-2_REV_A"
        Input:  "N106301-2.pdf"           Output: "N106301"
    """
    if not filename:
        return None
    base = os.path.splitext(filename)[0]
    n_number = extract_n_nest(base)
    if n_number:
        return n_number
    # Handle REV patterns
    if '_REV_' in base:
        # Case 1: REV_ followed directly by hyphens (preserve one hyphen)
        if re.search(r'_REV_-+$', base):
            base = re.sub(r'(_REV_)-+$', r'\1-', base)
            return base
        # Case 2: REV_ followed by character(s) and then hyphens (remove all trailing hyphens)
        elif re.search(r'_REV_[^-]+-+$', base):
            base = re.sub(r'(_REV_[^-]+)-+$', r'\1', base)
            return base
    return base.strip()

def extract_base_number(filename):
    """
    Extract base part number (digits and dash) from filename.
    Example:
        Input:  "106301-2_REV_A.pdf"   Output: "106301-2"
        Input:  "106301-2-SS.pdf"      Output: "106301-2"
    """
    if not filename:
        return "NO_MATCH"
    n_number = extract_n_nest(filename)
    if n_number:
        return n_number
    baseItem = remove_revision_info(filename)
    match = re.match(r'^([\d-]+)', baseItem)
    if match:
        return match.group(1).rstrip('-')
    return "NO_MATCH"

def extract_suffix(filename, ALLOWED_SUFFIXES):
    """
    Extract allowed suffix (e.g. -SS) from filename.
    Example:
        Input:  "106301-2-SS_REV_A.pdf"   Output: "-SS"
        Input:  "106301-2.pdf"            Output: "NO_SUFFIX"
    """
    if not filename:
        return "NO_SUFFIX"
    baseItem = remove_revision_info(filename)
    for suffix in ALLOWED_SUFFIXES:
        if suffix in baseItem:
            return suffix
    return "NO_SUFFIX"

def extract_revision(filename):
    """
    Extract revision letter, symbol, or number from filename.
    Example:
        Input:  "106301-2_REV_A.pdf"   Output: "A"
        Input:  "106301-2_REV_-.pdf"   Output: "-"
        Input:  "106301-2_REV_1.pdf"   Output: "1"
        Input:  "106301-2_REV_2.pdf"   Output: "2"
        Input:  "106301-2.pdf"         Output: "NaN"
    """
    if not filename:
        return "NaN"
    # Updated pattern to match letters, hyphens, or digits
    revMatch = re.search(r'_REV_([A-Za-z\d-])', filename)
    if revMatch:
        return revMatch.group(1).upper()
    return "NaN"


def extract_rev_rank(rev):
    """
    Extract revision rank for sorting purposes.
    Examples:
        Input: "-"     Output: 0    (dash revision = rank 0)
        Input: "A"     Output: 1    (letter A = rank 1)
        Input: "B"     Output: 2    (letter B = rank 2)
        Input: "1"     Output: 1    (REV_1 = rank 1)
        Input: "2"     Output: 2    (REV_2 = rank 2)
        Input: "NaN"   Output: -1   (no revision)
    """
    if not rev or rev == "NaN":
        return -1
    if rev == "-":
        return 0
    if rev.isalpha() and len(rev) == 1:
        return ord(rev.upper()) - ord('A') + 1
    if rev.isdigit():
        return int(rev)
    return -1

def extract_base_with_suffix(baseNumber, suffix):
    """
    Extract base number with suffix, with special logic for 6-digit numbers.
    
    If the baseNumber starts with exactly 6 consecutive digits (no dashes in first 6 positions), 
    return just the base number without suffix.
    Otherwise, return baseNumber + suffix.
    
    Example:
        Input:  baseNumber="102314-2", suffix="-SS"   Output: "102314-2" (starts with 6 digits)
        Input:  baseNumber="06-02", suffix="-SS"   Output: "06-02-SS" (has dash in first 6)
        Input:  baseNumber="106301-2", suffix="-SS"   Output: "106301-2" (starts with 6 digits)
        Input:  baseNumber="12345-2", suffix="-SS"    Output: "12345-2-SS" (only 5 digits at start)
    """
    if baseNumber == "NO_MATCH" or suffix == "NO_SUFFIX":
        return baseNumber
    
    # Check if baseNumber starts with exactly 6 consecutive digits
    if len(baseNumber) >= 6 and baseNumber[:6].isdigit():
        return baseNumber  # Return just the base number
    
    return f"{baseNumber}{suffix}"

