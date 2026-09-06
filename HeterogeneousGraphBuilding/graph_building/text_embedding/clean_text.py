from typing import List
import re
import torch.nn.functional as F

def clean_commit_message(message:str) -> str:
    """
    Clean commit message based on commonly observed pattern in commit text.

    Returns str:
    - clean_subject + clean_body
    """
    # split commit into lines based on new line char
    lines = message.split('\n', 1)
    raw_subject = lines[0].strip()

    raw_body = ""

    if len(lines) > 1:
        raw_body = lines[1].strip()
    
    # remove white space and lower case
    clean_subject = re.sub(r'\s+', ' ', raw_subject).strip().lower()
    clean_body = re.sub(r'\s+', ' ', raw_body).strip().lower()
    
    # KAFKA-123, CAMEL-123, HHH-123, WFLY-123, HBASE-123, HADOOP-123, BEAM-123
    issue_pattern = r'\b[A-Z]{2,7}-\d+\b'
    
    # replace actual issue with <ISSUE_ID>
    clean_subject = re.sub(issue_pattern, '<ISSUE_ID>', clean_subject, flags=re.IGNORECASE)
    clean_body = re.sub(issue_pattern, '<ISSUE_ID>', clean_body, flags=re.IGNORECASE)
    
    # observed patterns that includes additional meta information in a commit message
    # (case sensitivity ignored)
    boilerplate_patterns = [
        r'signed-off-by:.*',
        r'co-authored-by:.*',
        r'change-id:.*',
        r'https?://\S+',
    ]

    for pattern in boilerplate_patterns:
        clean_body = re.sub(pattern, '', clean_body, flags=re.IGNORECASE)
    
    # Clean up extra whitespace after removal
    clean_body = re.sub(r'\s+', ' ', clean_body).strip().lower()
        
    # normalize verbs into single format (present simple)
    verb_map = {
        r'\bfixing\b': 'fix',
        r'\bfixed\b': 'fix',
        r'\bfixes\b': 'fix',
        r'\badding\b': 'add',
        r'\badds\b': 'add',
        r'\bremoving\b': 'remove',
        r'\bremoved\b': 'remove',
        r'\bmigrated\b': 'migrate',
        r'\bmigrates\b': 'migrate',
    }
        
    for pattern, replacement in verb_map.items():
        clean_subject = re.sub(pattern, replacement, clean_subject, flags=re.IGNORECASE)
    
    return clean_subject+": "+ clean_body

def clean_pr_title(raw_title:str) -> str:
    """
    Clean PR Title based on commonly observed pattern.

    Returns str:
    - clean_title
    """

    # remove white space and lower case
    clean_title = re.sub(r'\s+', ' ', raw_title).strip()

    clean_title = re.sub(r":", "", clean_title)

    # KAFKA-123, CAMEL-123, HHH-123, WFLY-123, HBASE-123, HADOOP-123, BEAM-123
    issue_pattern = r'\b[A-Z]{2,7}-\d+\b'
    # replace actual issue with <ISSUE_ID>
    clean_title = re.sub(issue_pattern, '<ISSUE_ID>', clean_title, flags=re.IGNORECASE)
   
    # [KAFKA-123], [CAMEL-123], [HHH-123], [WFLY-123], [HBASE-123], [HADOOP-123], [BEAM-123]
    issue_pattern_with_bracket = r"\[<ISSUE_ID>\]"
    # replace actual issue with [<ISSUE_ID>]
    clean_title = re.sub(issue_pattern_with_bracket, '<ISSUE_ID>', clean_title, flags=re.IGNORECASE)
    
    # normalize verbs into single format (present simple)
    verb_map = {
        r'\bfixing\b': 'fix',
        r'\bfixed\b': 'fix',
        r'\bfixes\b': 'fix',
        r'\badding\b': 'add',
        r'\badds\b': 'add',
        r'\bremoving\b': 'remove',
        r'\bremoved\b': 'remove',
        r'\bmigrated\b': 'migrate',
        r'\bmigrates\b': 'migrate',
    }
        
    for pattern, replacement in verb_map.items():
        clean_title = re.sub(pattern, replacement, clean_title, flags=re.IGNORECASE)

    # Clean up extra whitespace after removal
    clean_title = re.sub(r'\s+', ' ', clean_title).strip()
        
    
    return clean_title


def clean_code_patch(raw_patch: str) -> str:
    """
    Clean a git diff/patch string for code embeddings.

    Removes diff metadata headers and strips leading diff markers,
    while keeping the actual code lines.
    """
    if not raw_patch:
        return ""

    skip_prefixes = (
        "diff --git ",
        "index ",
        "--- ",
        "+++ ",
        "@@",
        "new file mode",
        "deleted file mode",
        "similarity index",
        "rename from",
        "rename to",
        "Binary files",
        "GIT binary patch",
        "literal ",
        "delta ",
    )

    cleaned_lines = []
    for line in raw_patch.splitlines():
        if line.startswith(skip_prefixes):
            continue
        if line.startswith("\\ No newline at end of file"):
            continue

        # Remove diff line prefixes (+, -, or space)
        if line.startswith(("+", "-", " ")):
            line = line[1:]

        cleaned_lines.append(line.rstrip())

    # Drop leading/trailing empty lines
    while cleaned_lines and cleaned_lines[0] == "":
        cleaned_lines.pop(0)
    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()

    return "\n".join(cleaned_lines)
