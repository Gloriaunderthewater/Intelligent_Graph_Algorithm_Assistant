from .domain_lexicon import detect_general_intent, detect_traffic_intent, should_rule_first_by_lexicon
from .query_mode_classifier import QueryMode, classify_query_mode


def resolve_domain_intent(command: str) -> tuple[str, str]:
    traffic_intent = detect_traffic_intent(command)
    if traffic_intent != "none":
        return "traffic", traffic_intent
    general_intent = detect_general_intent(command)
    if general_intent != "none":
        return "general", general_intent
    return "general", "none"


def should_route_rule_first(command: str) -> bool:
    query_mode = classify_query_mode(command)
    if query_mode == "explain":
        return False
    if query_mode == "mixed":
        return True
    return should_rule_first_by_lexicon(command)


def resolve_query_mode(command: str) -> QueryMode:
    return classify_query_mode(command)
