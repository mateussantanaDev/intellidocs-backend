# app/config_plans.py

PLAN_LIMITS = {
    "basic": {
        "name": "Básico (Sem IA)",
        "ai_enabled": False,       # Sistema sem IA
        "ai_chat_limit": 0,
        "reports_limit": 4,        # 4 relatórios/mês
        "pages_upload_limit": 100, # Limite de páginas/mês
        "can_highlight": False     # Feature extra bloqueada
    },
    "pro": {
        "name": "Profissional (IA Limitada)",
        "ai_enabled": True,
        "ai_chat_limit": 50,       # 50 perguntas pro chat/mês
        "reports_limit": 10,       # 10 relatórios/mês
        "pages_upload_limit": 1000,
        "can_highlight": True
    },
    "enterprise": {
        "name": "Enterprise (IA Generosa)",
        "ai_enabled": True,
        "ai_chat_limit": 500,      # 500 perguntas/mês
        "reports_limit": 30,       # 30 relatórios/mês
        "pages_upload_limit": 5000,
        "can_highlight": True
    }
}

# Plano padrão caso dê erro no banco
DEFAULT_PLAN = "basic"