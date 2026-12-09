---
description: "Configura daimon en Google Antigravity (CLI, IDE y Antigravity 2.0) y comparte memoria de proyecto y reglas GEMINI.md con Gemini CLI."
---

# Antigravity

El soporte para Antigravity viene incluido dentro del paquete `daimon-briefing` (`daimon hooks install antigravity` y `daimon skill install antigravity`), cubriendo Antigravity CLI (`agy`), Antigravity IDE y la aplicación de escritorio Antigravity 2.0.

## Instalación

```sh
daimon hooks install antigravity
daimon skill install antigravity
```

`daimon hooks install antigravity` copia los dos scripts de hook y los módulos auxiliares de librería estándar en `~/.gemini/config/hooks/`, integra el grupo `"daimon"` (`SessionStart` y `Stop`) en `~/.gemini/config/hooks.json` y registra el [servidor MCP](../reference/mcp.md) de solo lectura en `~/.gemini/config/mcp_config.json` bajo `mcpServers.daimon`. Los demás grupos de hooks y servidores MCP existentes se conservan intactos, escribiendo respaldos `.daimon-backup-<epoch>` antes de cada cambio.

Para quitar el registro de daimon conservando tus demás hooks y servidores MCP:

```sh
daimon hooks remove antigravity
```

Inicia una **nueva** sesión de Antigravity después de instalar para que el host cargue los archivos `hooks.json` y `mcp_config.json` actualizados.

## Qué hace cada hook

- **`daimon-antigravity-session-start.py`** (`SessionStart`): ejecuta `daimon brief --label` para el espacio de trabajo de la sesión (`cwd`, o `workspacePaths[0]` como respaldo) y emite `protojson` estricto (`injectSteps` con un paso `systemMessage`). Los avisos para el operador usan `metadata.user_markdown` con `systemMessage` vacío para no contaminar el contexto del modelo. También lanza `daimon heal` y un barrido de recuperación (`sweep_orphans`) que serializa cualquier sesión previa del mismo proyecto cuyos últimos turnos hayan caído dentro de la ventana de regulación del hook `Stop`.
- **`daimon-antigravity-stop.py`** (`Stop`): Antigravity expone `Stop` al cierre de cada turno en lugar de un evento `SessionEnd` separado. Este hook lanza `daimon serialize <transcriptPath> --session <conversationId>` en segundo plano, regulado por conversación mediante `DAIMON_ANTIGRAVITY_MIN_SERIALIZE_INTERVAL` (por defecto `300` segundos; usa `0` para serializar en cada turno o `DAIMON_ANTIGRAVITY_SERIALIZE_ON_STOP=0` para desactivar la captura). Las conversaciones de subagentes (sin turnos `USER_EXPLICIT`) se omiten automáticamente.

## Enseñar el protocolo al agente

```sh
daimon skill install antigravity             # global: ~/.gemini/GEMINI.md + ~/.gemini/config/skills/daimon-end/SKILL.md
daimon skill install antigravity --project   # repo:   GEMINI.md + .agent/skills/daimon-end/SKILL.md
```

Antigravity aplica un límite de 24,000 bytes por archivo de reglas en `GEMINI.md`; `daimon skill install antigravity` avisa si el archivo combinado supera ese tamaño. Las skills usan carga progresiva y se activan según su descripción.

## Uso conjunto con Gemini CLI

Antigravity y [Gemini CLI](./gemini.md) conviven bajo `~/.gemini/` y comparten memoria de proyecto de forma transparente:

1. **Memoria de proyecto compartida**: Daimon enruta los checkpoints por directorio de proyecto (`~/.daimon/checkpoints/<project-slug>/`), de modo que las sesiones en Gemini CLI y en Antigravity sobre el mismo repositorio leen y escriben el mismo historial de briefings.
2. **Configuraciones sin colisión y reglas `GEMINI.md` compartidas**: Gemini CLI lee hooks y MCP desde `~/.gemini/settings.json`, mientras que Antigravity usa `~/.gemini/config/hooks.json` y `~/.gemini/config/mcp_config.json`. Ambos leen `~/.gemini/GEMINI.md` y `<repo>/GEMINI.md`, donde daimon mantiene un único bloque idempotente con marcadores `daimon:skill`.

## Importar sesiones pasadas

Las transcripciones de Antigravity se guardan en `~/.gemini/{antigravity,antigravity-cli,antigravity-ide}/brain/<conversationId>/.system_generated/logs/transcript_full.jsonl` (junto a un `transcript.jsonl` compacto). Como las filas JSONL no registran un campo `cwd`, pasa `--project` y `--transcript` explícitamente:

```sh
daimon import --project /ruta/al/repo --transcript ~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript_full.jsonl
```

Consulta [Importar sesiones pasadas](../guides/import-past-sessions.md) para ver opciones de planificación (`--plan`) y límite de llamadas (`--max-calls`).
