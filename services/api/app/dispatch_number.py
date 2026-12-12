import re


def is_test_dispatch_number(number: str, deny_list: set[str]) -> bool:
    compact = re.sub(r"[\s-]", "", number)
    if not re.fullmatch(r"\+?[0-9]+", compact) or not deny_list:
        return False
    local = re.sub(r"^(\+91|0)", "", compact, count=1)
    return bool(local) and compact not in deny_list and local not in deny_list
