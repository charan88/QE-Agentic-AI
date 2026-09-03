"""Locator extraction, mapping, and validation utilities."""

import re
from typing import Dict, List, Optional, Tuple
from migration_state import Evidence


# Selenium locator patterns for Java code
SELENIUM_LOCATOR_PATTERNS = {
    "id": [
        r'\.findElement\(By\.id\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(id\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "name": [
        r'\.findElement\(By\.name\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(name\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "className": [
        r'\.findElement\(By\.className\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(className\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "tagName": [
        r'\.findElement\(By\.tagName\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(tagName\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "linkText": [
        r'\.findElement\(By\.linkText\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(linkText\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "partialLinkText": [
        r'\.findElement\(By\.partialLinkText\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(partialLinkText\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "xpath": [
        r'\.findElement\(By\.xpath\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(xpath\s*=\s*["\']([^"\']+)["\']\)',
    ],
    "cssSelector": [
        r'\.findElement\(By\.cssSelector\(["\']([^"\']+)["\']\)\)',
        r'@FindBy\(css\s*=\s*["\']([^"\']+)["\']\)',
    ],
}

# Playwright locator method mapping
PLAYWRIGHT_LOCATOR_MAP: Dict[str, str] = {
    "id": "getByRole",
    "name": "getByPlaceholder",
    "className": "locator",
    "tagName": "locator",
    "linkText": "getByRole",
    "partialLinkText": "getByRole",
    "xpath": "locator",
    "cssSelector": "locator",
}


def extract_locators(selenium_code: str) -> List[Dict[str, str]]:
    """Extract all locators from Selenium Java source code."""
    locators = []
    lines = selenium_code.split('\n')
    
    for line_num, line in enumerate(lines, start=1):
        line = line.strip()
        for locator_type, patterns in SELENIUM_LOCATOR_PATTERNS.items():
            for pattern in patterns:
                matches = re.finditer(pattern, line)
                for match in matches:
                    value = match.group(1)
                    locators.append({
                        "type": locator_type,
                        "value": value,
                        "line": line_num,
                        "context": line[:100],
                    })
    
    return locators


def map_locator_to_playwright(
    locator_type: str,
    locator_value: str,
    element_role: Optional[str] = None,
    element_label: Optional[str] = None,
) -> Tuple[str, str]:
    """Map a Selenium locator to Playwright locator syntax."""
    if locator_type == "id":
        return "locator", f'`[id="{escape_css_selector(locator_value)}"]`'
    
    elif locator_type == "name":
        if element_label:
            return "getByLabel", f'"{element_label}"'
        return "getByPlaceholder", f'"{escape_placeholder(locator_value)}"'
    
    elif locator_type == "className":
        classes = locator_value.split()
        if len(classes) == 1:
            return "locator", f'".{escape_css_class(classes[0])}"'
        return "locator", f'".{escape_css_class(classes[0])}"'
    
    elif locator_type == "tagName":
        return "locator", f'{locator_value.lower()}'
    
    elif locator_type == "linkText":
        return "getByRole", f'Link, {name=escape_quotes(locator_value)}'
    
    elif locator_type == "partialLinkText":
        return "getByRole", f'Link, {name:/.*' + re.escape(locator_value) + '.*/}'
    
    elif locator_type == "xpath":
        return "locator", f'xpath={convert_xpath_to_playwright(locator_value)}'
    
    elif locator_type == "cssSelector":
        return "locator", f'"{convert_css_to_playwright(locator_value)}"'
    
    else:
        return "locator", f'"{escape_quotes(locator_value)}"'


def convert_xpath_to_playwright(xpath: str) -> str:
    """Convert XPath expression to Playwright format."""
    xpath = xpath.strip()
    if xpath.startswith('//'):
        return f'"{xpath}"'
    return f'"{xpath}"'


def convert_css_to_playwright(css: str) -> str:
    """Convert CSS selector for Playwright compatibility."""
    return escape_css_selector(css.strip('"\''))


def escape_css_selector(selector: str) -> str:
    """Escape special CSS selector characters."""
    special_chars = ['#', '.', '[', ']', '(', ')', ' ', ':', '>', '+', '~', '*']
    for char in special_chars:
        if char in selector and char not in ['#', '.']:
            pass
    return selector


def escape_css_class(class_name: str) -> str:
    """Escape CSS class name for selector."""
    return class_name.replace('.', '\\.').replace(' ', '.')


def escape_placeholder(text: str) -> str:
    """Escape placeholder text for Playwright getByPlaceholder."""
    return text.strip()


def escape_quotes(text: str) -> str:
    """Escape quotes within text values."""
    return text.replace('"', '\\"')


def validate_locator(locator_type: str, locator_value: str) -> Tuple[bool, Optional[str]]:
    """Validate a locator for potential issues."""
    issues = []
    
    if not locator_value:
        return False, "Empty locator value"
    
    if locator_type == "xpath":
        if "//*[1]" in locator_value or "//*[last()]" not in locator_value:
            if locator_value.count('/') > 5:
                issues.append("Deeply nested XPath may be fragile")
    
    elif locator_type == "id":
        if not re.match(r'^[a-zA-Z][a-zA-Z0-9_-]*$', locator_value):
            issues.append("ID may not follow standard naming conventions")
    
    elif locator_type == "cssSelector":
        if locator_value.count(' ') > 3:
            issues.append("Complex CSS selector may be fragile")
    
    if issues:
        return True, "; ".join(issues)
    return True, None


def suggest_robust_locator(
    locator_type: str,
    locator_value: str,
    available_roles: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """Suggest more robust locator alternatives."""
    suggestions = []
    
    if locator_type == "xpath":
        suggestions.append({
            "type": "cssSelector",
            "value": f"data-testid or unique attribute",
            "priority": 1,
            "reason": "Prefer data attributes over XPath for stability",
        })
    
    elif locator_type == "cssSelector":
        if "nth=" in locator_value or ":nth-child" in locator_value:
            suggestions.append({
                "type": "role",
                "value": "getByRole with name",
                "priority": 1,
                "reason": "Role-based locators are more resilient to UI changes",
            })
    
    elif locator_type == "className":
        suggestions.append({
            "type": "data-testid",
            "value": "Add data-testid attribute",
            "priority": 1,
            "reason": "Data test IDs provide stable element identification",
        })
    
    return suggestions


def generate_locator_evidence(
    original_locator: Dict[str, str],
    playwright_locator: str,
    is_valid: bool,
    issues: Optional[str] = None,
) -> Evidence:
    """Generate evidence record for locator mapping."""
    return Evidence(
        id=f"loc-{original_locator.get('value', 'unknown')[:20]}",
        type="LOCATOR_MAPPING",
        description=f"Mapped {original_locator.get('type')} '{original_locator.get('value')}' to {playwright_locator}",
        source="locator_utils.py",
    )


def extract_test_actions(selenium_code: str) -> List[Dict[str, str]]:
    """Extract test actions (click, type, select, etc.) from Selenium code."""
    actions = []
    
    action_patterns = {
        "click": [
            r'\.click\(\)',
            r'\.submit\(\)',
        ],
        "type": [
            r'\.sendKeys\(["\']([^"\']+)["\']\)',
            r'\.sendKeys\(\s*Keys\.[A-Z_]+\s*\)',
        ],
        "clear": [
            r'\.clear\(\)',
        ],
        "select": [
            r'\.selectBy[A-Za-z]+\(["\']([^"\']+)["\']\)',
        ],
        "hover": [
            r'\.moveToElement\(',
            r'\.hover\(',
        ],
    }
    
    for action_type, patterns in action_patterns.items():
        for pattern in patterns:
            matches = re.finditer(pattern, selenium_code)
            for match in matches:
                actions.append({
                    "action": action_type,
                    "match": match.group(0),
                    "value": match.group(1) if match.groups() else None,
                    "line": selenium_code[:match.start()].count('\n') + 1,
                })
    
    return actions


def map_action_to_playwright(action: Dict[str, str]) -> str:
    """Map Selenium action to Playwright equivalent."""
    action_type = action.get("action")
    value = action.get("value")
    
    if action_type == "click":
        return "await locator.click();"
    elif action_type == "type":
        if value:
            return f'await locator.fill("{escape_quotes(value)}");'
        return "await locator.fill('');"
    elif action_type == "clear":
        return "await locator.clear();"
    elif action_type == "select":
        if value:
            return f'await locator.selectOption({{ value: "{escape_quotes(value)}" }});'
    elif action_type == "hover":
        return "await locator.hover();"
    
    return f"await locator.{action_type}();"


def compare_locator_robustness(
    selenium_locator: Dict[str, str],
    playwright_locator: str,
) -> Tuple[int, List[str]]:
    """Compare robustness scores between Selenium and Playwright locators."""
    score = 50
    reasons = []
    
    sel_type = selenium_locator.get("type", "")
    sel_value = selenium_locator.get("value", "")
    
    if sel_type == "id":
        score += 30
        reasons.append("ID locators are typically stable")
    elif sel_type == "xpath":
        score -= 20
        reasons.append("XPath can be fragile to DOM changes")
    elif sel_type == "cssSelector":
        score += 10
        reasons.append("CSS selectors offer good balance")
    
    if "contains(" in sel_value.lower() or "text()" in sel_value.lower():
        score -= 15
        reasons.append("Text-based XPath is particularly fragile")
    
    if playwright_locator.startswith("getByRole") or playwright_locator.startswith("getByLabel"):
        score += 20
        reasons.append("Semantic locators improve resilience")
    
    return max(0, min(100, score)), reasons