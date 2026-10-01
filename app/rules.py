"""Rules every coding agent gets, whatever the backend."""

# Agents share the host's Docker with the user: a `down -v` overnight wiped the
# dev Postgres volume (the user's test database included).
SHARED_INFRA_RULE = (
    "Infraestrutura compartilhada: nunca apague dados nem infraestrutura existente. Proibido "
    "`docker compose down -v`, `docker volume rm`, `docker volume prune`, `docker system prune`, "
    "`docker rm` de containers que voce nao criou, e DROP DATABASE/DROP SCHEMA fora de bancos de "
    "teste (*_test). Para aplicar mudancas de compose use `docker compose up -d <servico>`; para "
    "testar algo destrutivo crie um projeto compose proprio (`-p <nome>-test`) e remova so ele."
)
