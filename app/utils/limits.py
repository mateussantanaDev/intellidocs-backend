# app/utils/limits.py
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.models import Tenant
from app.config_plans import PLAN_LIMITS, DEFAULT_PLAN

def check_limit(tenant: Tenant, feature: str, db: Session = None, increment: bool = False):
    """
    Verifica se o Tenant pode usar uma funcionalidade.
    feature options: 'ai_chat', 'reports', 'upload_pages'
    """
    plan_code = tenant.plan_type if tenant.plan_type in PLAN_LIMITS else DEFAULT_PLAN
    rules = PLAN_LIMITS[plan_code]

    # 1. Verifica se a feature está habilitada no plano (ex: IA no Basic)
    if feature == "ai_chat" and not rules["ai_enabled"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail=f"Seu plano ({rules['name']}) não possui acesso a Inteligência Artificial. Faça o upgrade."
        )

    # 2. Verifica Limites Numéricos
    limit_key = f"{feature}_limit" # ex: reports_limit
    usage_key = f"usage_{feature}" # ex: usage_reports (coluna no banco)

    if limit_key in rules:
        limit = rules[limit_key]
        current_usage = getattr(tenant, usage_key, 0)

        if current_usage >= limit:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED, # 402 = Payment Required (bom para SaaS)
                detail=f"Limite mensal de {feature} atingido ({current_usage}/{limit}). Faça upgrade ou aguarde o próximo ciclo."
            )

    # 3. Se passou e a flag increment for True, consome 1 crédito
    if increment and db:
        new_val = getattr(tenant, usage_key) + 1
        setattr(tenant, usage_key, new_val)
        db.add(tenant)
        db.commit()
        db.refresh(tenant)