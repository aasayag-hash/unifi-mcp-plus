# unifi-mcp-plus

[English](README.md) | **Español**

Un servidor [MCP](https://modelcontextprotocol.io) para que un asistente de IA como Claude pueda ver tu red UniFi y, si lo permitís, administrarla. Un solo servidor cubre tres cosas:

| Fuente | Qué ofrece | Qué necesita |
|---|---|---|
| **UniFi Network, API interna** | 223 tools: clientes, dispositivos, WiFi, firewall, NAT, QoS, port forwards, VPN, flujos de tráfico, IPS, backups… | Dirección y credenciales de la consola |
| **UniFi Network, API oficial** | Todas las operaciones que Ubiquiti documenta para la versión de *tu* consola: switch stacks, MC-LAG, invitados del hotspot, perfiles RADIUS, device tags, túneles site-to-site y más | Una API key de Network |
| **UniFi Site Manager** | Hosts, sitios y dispositivos de todas tus consolas, métricas del ISP y SD-WAN (solo lectura) | Una API key de Site Manager (opcional) |

Arranca en **solo lectura**. Para hacer cambios hay que habilitarlos.

> **No oficial.** No está hecho, avalado ni soportado por Ubiquiti. Deriva de [sirkirby/unifi-mcp](https://github.com/sirkirby/unifi-mcp), de Chris Kirby, que aporta las 223 tools de la API interna y las de Site Manager. Si no necesitás lo que se agrega acá, usá directamente ese proyecto: cubre más productos y publica versiones seguido.

## Qué agrega al original

- Site Manager y Network en un solo servidor.
- Tools genéricas sobre los documentos OpenAPI que publica Ubiquiti, según la versión de tu consola.
- Modo de solo lectura activado por defecto.
- Un script de mantenimiento que sigue los documentos de Ubiquiti y el proyecto original.

## Requisitos

- Una consola con UniFi OS (Dream Machine, Cloud Gateway, Cloud Key…). Las tools de la API oficial necesitan UniFi Network 9.0.120 o posterior.
- [uv](https://docs.astral.sh/uv/getting-started/installation/). Descarga Python 3.13 por su cuenta.
- [Git](https://git-scm.com/downloads).

## Instalación

```bash
git clone https://github.com/aasayag-hash/unifi-mcp-plus.git
cd unifi-mcp-plus
uv sync --package unifi-network-mcp
```

En Windows, si el clonado falla con "Filename too long", ejecutá antes `git config --global core.longpaths true`.

### 1. Crear las credenciales

Guardá cada secreto en un archivo propio que solo vos puedas leer. No los pegues en un chat.

- **API key de Network** (API oficial): en UniFi Network, *Settings → Control Plane → Integrations*.
- **Usuario local** (API interna): en UniFi OS, creá un administrador con acceso solo local. Si no vas a hacer cambios, alcanza con un rol de solo lectura.
- **API key de Site Manager** (opcional): en [unifi.ui.com](https://unifi.ui.com), *Settings → API Keys*. Elegí **Read Only**.

### 2. Agregarlo a tu cliente

**Claude Code**

```bash
claude mcp add unifi --scope user \
  -e UNIFI_NETWORK_HOST=192.168.1.1 \
  -e UNIFI_NETWORK_USERNAME=mcp-reader \
  -e UNIFI_NETWORK_PASSWORD_FILE=/ruta/a/network-password \
  -e UNIFI_NETWORK_API_KEY_FILE=/ruta/a/network-api-key \
  -e UNIFI_SITEMANAGER_API_KEY_FILE=/ruta/a/sitemanager-api-key \
  -- uv run --directory /ruta/a/unifi-mcp-plus --no-sync unifi-mcp-plus
```

**Claude Desktop**: *Settings → Developer → Edit Config* y reiniciá la aplicación.

```json
{
  "mcpServers": {
    "unifi": {
      "command": "uv",
      "args": ["run", "--directory", "/ruta/a/unifi-mcp-plus", "--no-sync", "unifi-mcp-plus"],
      "env": {
        "UNIFI_NETWORK_HOST": "192.168.1.1",
        "UNIFI_NETWORK_USERNAME": "mcp-reader",
        "UNIFI_NETWORK_PASSWORD_FILE": "/ruta/a/network-password",
        "UNIFI_NETWORK_API_KEY_FILE": "/ruta/a/network-api-key",
        "UNIFI_SITEMANAGER_API_KEY_FILE": "/ruta/a/sitemanager-api-key"
      }
    }
  }
}
```

En el JSON de Windows, escribí las rutas con `/` o `\\`.

### 3. Probarlo

Preguntale a tu asistente:

- "¿Qué versión de la API oficial está usando mi servidor UniFi?"
- "Listá mis dispositivos UniFi y decime cuáles tienen una actualización."
- "¿Tengo algún switch stack?"
- "¿Cómo estuvo la latencia de mi ISP en las últimas 24 horas?" (Site Manager)

## Configuración

| Variable | Por defecto | Para qué sirve |
|---|---|---|
| `UNIFI_NETWORK_HOST` | obligatoria | Dirección de la consola |
| `UNIFI_NETWORK_USERNAME`, `UNIFI_NETWORK_PASSWORD` | – | Usuario local, para la API interna |
| `UNIFI_NETWORK_API_KEY` | – | API key de Network, para la API oficial |
| `UNIFI_SITEMANAGER_API_KEY` | – | API key de Site Manager |
| `UNIFI_NETWORK_READ_ONLY` | `true` | Con `false` se permiten cambios |
| `UNIFI_NETWORK_SSL_FINGERPRINT` | – | SHA-256 del certificado de la consola. **Recomendada**: sin ella, o sin `UNIFI_NETWORK_VERIFY_SSL=true`, el certificado no se verifica |
| `UNIFI_NETWORK_SITE` | `default` | Sitio sobre el que se trabaja |
| `UNIFI_MCP_PLUS_CACHE_DIR` | la carpeta de caché de tu usuario | Dónde se guardan los documentos de la API |

Todos los secretos aceptan también el sufijo `_FILE`, como en los ejemplos. En [.env.example](.env.example) está la lista; las opciones heredadas están en la [guía de configuración de Network](apps/network/docs/configuration.md) (en inglés).

## Permitir cambios

Configurá `UNIFI_NETWORK_READ_ONLY=false`. A partir de ahí:

- Las tools que modifican algo primero devuelven una vista previa y solo actúan al llamarlas de nuevo con `confirm=true`.
- `unifi_official_write` exige además un token de un solo uso, que sale de su propia vista previa y vale solo para esos mismos argumentos.
- La vista previa prueba que el pedido se le mostró al asistente, no que lo aprobó una persona. **Dejá activados los permisos de tu cliente** para estas tools.
- Podés bloquear tipos de cambio puntuales, por ejemplo con `UNIFI_POLICY_NETWORK_DELETE=false`. Los bloqueos valen también para la API oficial. Más detalles en [permisos](apps/network/docs/permissions.md) (en inglés).

## Tools que se agregan

| Tool | Qué hace |
|---|---|
| `unifi_official_search` | Busca operaciones oficiales y muestra sus parámetros y esquemas |
| `unifi_official_read` | Ejecuta una lectura |
| `unifi_official_write` | Muestra la vista previa de un cambio y lo ejecuta |
| `unifi_api_status` | Muestra la versión de tu consola, el documento en uso y si hay otros más nuevos |

Los ID de la API oficial no son intercambiables con los de las otras tools.

## Actualizar

```bash
git pull
uv sync --package unifi-network-mcp
```

Después reiniciá tu cliente.

El servidor nunca se modifica solo. Descarga de `developer.ui.com` el documento de la API que corresponde a la versión de tu consola, y lo usa únicamente si su hash coincide con el revisado en [api-lock.json](apps/network/src/unifi_network_mcp/official_api/api-lock.json). Si tu consola es más nueva que todos los documentos conocidos, usa el más reciente.

### Para quien mantiene el repo

```bash
uv sync --all-packages --all-groups --all-extras
uv run --no-sync python scripts/update.py --check   # ¿qué hay de nuevo?
uv run --no-sync python scripts/update.py           # aplicarlo en una rama nueva
```

El script registra los documentos nuevos, fusiona los cambios del proyecto original, regenera el manifiesto de tools, corre los tests e imprime un informe. Nunca hace commit ni push. Si hay conflictos, los lista: resolvelos, hacé `git add` de esos archivos y ejecutalo otra vez con `--finish`.

## Problemas frecuentes

| Síntoma | Solución |
|---|---|
| "The official Network API needs an API key" | Configurá `UNIFI_NETWORK_API_KEY_FILE`. |
| "No Site Manager API key is configured" | Configurá `UNIFI_SITEMANAGER_API_KEY_FILE`. La clave de Network no sirve ahí. |
| "…server is in read-only mode" | Es lo esperado por defecto. Ver [Permitir cambios](#permitir-cambios). |
| "The … API document … changed since it was reviewed" | Ubiquiti editó un documento ya publicado. Actualizá este servidor. Las demás tools siguen funcionando. |
| "This console runs Network …, older than…" | Las tools de la API oficial necesitan Network 9.0.120 o posterior. Las demás siguen funcionando. |
| Error de certificado después de cambiar o resetear la consola | Actualizá `UNIFI_NETWORK_SSL_FINGERPRINT`. |

## Créditos y licencia

MIT. Copyright (c) 2025 Chris Kirby por el proyecto original, y (c) 2026 aasayag-hash por los cambios hechos acá. Ver [LICENSE](LICENSE) y [UPSTREAM.md](UPSTREAM.md).

UniFi y Ubiquiti son marcas de Ubiquiti Inc.
