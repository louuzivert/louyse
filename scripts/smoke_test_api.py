from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from decimal import Decimal
from typing import Any

BASE_URL = "http://127.0.0.1:8010"


def req(method: str, path: str, data: dict | None = None, token: str | None = None) -> Any:
    body = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        body = json.dumps(data).encode("utf-8")

    request = urllib.request.Request(f"{BASE_URL}{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode("utf-8")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} falhou: HTTP {exc.code} - {detail}") from exc


def main() -> None:
    health = req("GET", "/health")
    if health.get("status") != "ok":
        raise RuntimeError("API sem status ok.")

    login_admin = req("POST", "/api/auth/login", {"email": "admin@louyse.com.br", "senha": "123456"})
    tok_admin = login_admin.get("access_token")
    if not tok_admin:
        raise RuntimeError("Login admin nao retornou token.")

    tag = str(uuid.uuid4())[:8]
    tipo = req(
        "POST",
        "/api/tipos-lavagem",
        {"nome": f"Lavagem API {tag}", "descricao": "Criado por smoke_test_api", "preco_base": "49.90", "ativo": True},
        token=tok_admin,
    )

    cliente = req(
        "POST",
        "/api/clientes",
        {
            "nome": f"Cliente API {tag}",
            "cpf_cnpj": f"{uuid.uuid4().int % 10**11:011d}",
            "telefone": "11977776666",
            "email": f"cliente.api.{tag}@teste.com",
            "consentimento_termos": True,
            "versao_termos": "v1.0",
            "consentimento_notificacao": True,
        },
        token=tok_admin,
    )

    veiculo = req(
        "POST",
        "/api/veiculos",
        {
            "cliente_id": cliente["id"],
            "placa": f"AP{tag[:1]}{tag[1:6]}".upper(),
            "modelo": "Onix",
            "marca": "Chevrolet",
            "categoria": "hatch",
            "ativo": True,
        },
        token=tok_admin,
    )

    qs = urllib.parse.urlencode(
        {
            "tipo_lavagem_id": tipo["id"],
            "categoria": "hatch",
            "dias": "90",
            "intervalo_entre_horarios_min": "15",
        }
    )
    hor = req("GET", f"/api/agendamentos/horarios-disponiveis?{qs}", token=tok_admin)
    slots = hor.get("slots") or []
    if not slots:
        raise RuntimeError("Nenhum slot livre encontrado pelo smoke_test_api (bootstrap 003 + seed com baias).")

    first = slots[0]
    ag_body: dict[str, Any] = {
        "cliente_id": cliente["id"],
        "veiculo_id": veiculo["id"],
        "tipo_lavagem_id": tipo["id"],
        "inicio_at": first["inicio_at"],
        "fim_at": first["fim_at"],
        "status": "aguardando_pagamento",
        "observacoes": "Criado no smoke test API",
    }
    if first.get("baia_id"):
        ag_body["baia_id"] = first["baia_id"]

    agendamento = req("POST", "/api/agendamentos", ag_body, token=tok_admin)

    pagamento = req(
        "POST",
        "/api/pagamentos",
        {
            "agendamento_id": agendamento["id"],
            "tipo": "taxa_agendamento",
            "valor": "999.99",
            "status": "confirmado",
        },
        token=tok_admin,
    )

    if Decimal(str(pagamento["valor"])).quantize(Decimal("0.01")) != Decimal("10.00"):
        raise RuntimeError(f"Taxa PIX deveria ser 10.00, retornou {pagamento['valor']!r}.")

    print("Smoke test API concluido com sucesso.")
    print(f"- cliente_id: {cliente['id']}")
    print(f"- veiculo_id: {veiculo['id']}")
    print(f"- agendamento_id: {agendamento['id']}")
    print(f"- pagamento_id: {pagamento['id']} (valor forçado no servidor: {pagamento['valor']})")


if __name__ == "__main__":
    main()
