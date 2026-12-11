---
description: "Se eliminó la memoria de equipo: daimon ya no escribe, sincroniza ni publica en un directorio de equipo compartido. Qué queda en disco y cómo copiarlo o borrarlo."
---

# Se eliminó la memoria de equipo

daimon es un núcleo de memoria local. Compartir memoria entre personas es tarea
del host que ejecuta daimon, así que el espejo git compartido que vivía acá ya
no existe.

## Qué cambió

- **Nada escribe el directorio de equipo.** Tus checkpoints ya no se reflejan
  en `~/.daimon/team`, y `DAIMON_TEAM=1` no lo vuelve a activar. Un forget ya
  no publica un tombstone ahí, y una cuarentena ya no se publica ahí.
- **No hay sincronización.** `daimon team init`, `daimon team sync` y `daimon
  team status` quedan un release más como stubs. Aceptan sus argumentos viejos,
  imprimen una línea diciendo que se eliminó la memoria de equipo y salen con
  código 2. El hook de inicio de sesión ya no lanza una sincronización.
- **Los comandos que alimentaban el espejo no existen.** `daimon trust
  republish`, `daimon forget --republish`, `daimon forget --resume --only
  publish` y `daimon configure --team-remote` se rechazan. `daimon configure
  --init` ya no pregunta por la memoria de equipo. `--author` sigue fijando
  `DAIMON_AUTHOR`, el nombre que se estampa en tus propias filas de ledger.
- **Nada lee el directorio de equipo tampoco.** Recall no lo busca,
  `daimon brief` no lo muestra, `daimon audit privacy` no lo escanea y el
  forget de un compañero nunca se aplica. `DAIMON_TEAM`, `DAIMON_TEAM_DIR`,
  `DAIMON_TEAM_PROJECT`, `DAIMON_TEAM_RETENTION_DAYS` y
  `DAIMON_TEAM_APPLY_FORGET` ya no se leen, y el archivo `daimon-team.toml` de
  un clon se ignora.
- **`daimon brief --team` se sigue aceptando.** Los archivos de reglas
  instalados antes todavía le dicen a los agentes que lo ejecuten, así que la
  opción se queda y el briefing es el que imprime `daimon brief`.

## Qué queda en disco

daimon no borra nada por vos. Si usabas la memoria de equipo, `~/.daimon/team`
(o el directorio que nombraba `DAIMON_TEAM_DIR`) y el repositorio remoto quedan
exactamente como los dejaste. daimon ya no los abre. Mientras exista
`~/.daimon/team`, `daimon status` imprime una línea diciendo que se eliminó la
memoria de equipo.

`daimon forget` ya no llega a ese directorio ni al historial git que hay
detrás, y `daimon audit privacy` ya no lo escanea. Un valor que olvidaste puede
seguir ahí en texto plano. Para cerrarlo:

1. Copiá afuera lo que quieras conservar de `~/.daimon/team`. Tus propios
   checkpoints ya están en `~/.daimon/checkpoints`.
2. Borrá el directorio.
3. Si usabas un remoto, borrá el repositorio, o reescribí su historial, en el
   host que lo sirve.

## El índice de recall

El índice de recall ya no incluye el directorio de equipo en el nombre con el
que se guarda. Un store en una ubicación propia (`--data-dir` o
`DAIMON_CHECKPOINT_DIR`) recibe por eso un archivo de índice nuevo y lo
reconstruye en el primer recall después de actualizar; el archivo viejo ya no
se usa y se puede borrar. El store por defecto conserva `~/.daimon/recall.db` y
lo reconstruye una vez porque cambió su contenido.
