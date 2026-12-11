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
- **El forget de un compañero nunca se aplica a tus archivos.**
  `DAIMON_TEAM_APPLY_FORGET` ya no se lee.
- **`daimon brief --team` se sigue aceptando.** Los archivos de reglas
  instalados antes todavía le dicen a los agentes que lo ejecuten, así que la
  opción se queda y el briefing es el que imprime `daimon brief`.

## Qué queda en disco

daimon no borra nada por vos. Si usabas la memoria de equipo, `~/.daimon/team`
(o el directorio que nombra `DAIMON_TEAM_DIR`) y el repositorio remoto quedan
exactamente como los dejaste. Un directorio dejado por una versión anterior se
sigue leyendo mientras `DAIMON_TEAM=1` esté definido; un release posterior deja
de leerlo también.

`daimon forget` ya no llega a ese directorio ni al historial git que hay
detrás. Un valor que olvidaste puede seguir ahí en texto plano. Para cerrarlo:

1. Copiá afuera lo que quieras conservar de `~/.daimon/team`.
2. Borrá el directorio.
3. Si usabas un remoto, borrá el repositorio, o reescribí su historial, en el
   host que lo sirve.

`daimon audit privacy` sigue reportando las copias de equipo que encuentre
hasta que el directorio desaparezca.
