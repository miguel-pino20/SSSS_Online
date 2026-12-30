#!/usr/bin/env bash
set -eu
case ${1:-} in
    probar-vs) echo "Prueba retirada por pérdida de voces. Reinicia el juego y comprueba VS sin diagnóstico." >&2; exit 2 ;;
    banco-vs|eventos-vs)
        modo=$1
        echo "Experimento solo para VS local. Puede interrumpir las voces o cerrar el juego."
        ;;
    guerra|vs) modo=$1 ;;
    *) echo "Uso: bash Diagnosticar-Narracion.sh guerra|vs|banco-vs|eventos-vs"; exit 2 ;;
esac
mapfile -t procesos < <(pgrep -ix 'SSSS[.]exe')
if (( ${#procesos[@]} != 1 )); then
    echo "Abre una sola instancia de SSSS.exe y deja el juego en el menú principal."
    exit 1
fi
registro="$(dirname "$0")/narracion-$modo-$(date +%Y%m%d-%H%M%S).log"
guion=$(mktemp)
trap 'rm -f -- "$guion"' EXIT
cat > "$guion" <<'EOF_GDB'
python
import gdb, time, os, re
game = gdb.selected_inferior()
# Direcciones de la versión de 32 bits con base 0x400000.
for address, signature in [
        (0x7e1a70,'558bec6aff6808aaf100'), (0x6dd1e3,'4883f8017714'),
        (0x79269f,'83f8020f855effffff'), (0x791cee,'83f80275078bcb'),
        (0x793106,'83f8020f851e010000'),
        (0x7931ea,'68ec461c01'), (0x793212,'39bbe8000000'), (0x7920ef,'52e80b0b0500')]:
    if bytes(game.read_memory(address, len(signature)//2)).hex() != signature:
        raise gdb.GdbError("Versión o base del juego incompatible")
log = open(os.environ["REGISTRO"], "x", buffering=1)
start = time.monotonic()
def record(message):
    line = f"{time.monotonic()-start:.2f}s {message}"
    print(line, flush=True)
    print(line, file=log)
class Monitor(gdb.Breakpoint):
    def __init__(self, address, reg, label):
        super().__init__(f"*{address:#x}", type=gdb.BP_HARDWARE_BREAKPOINT)
        self.reg, self.label = reg, label
    def stop(self):
        frame = gdb.selected_frame()
        if self.reg == "esp":
            # Entrada de la rutina de carga de bancos en x86 de 32 bits.
            sp = int(frame.read_register("esp")) & 0xffffffff
            try:
                args = bytes(game.read_memory(sp, 12))
                caller = int.from_bytes(args[:4], "little")
                slot = int.from_bytes(args[4:8], "little")
                ptr = int.from_bytes(args[8:], "little")
                name = bytes(game.read_memory(ptr, 96)).split(b"\0", 1)[0]
                if re.fullmatch(rb"[A-Za-z0-9_./\\-]+", name):
                    record(f"SOLICITUD canal={slot} banco={name.decode()} retorno={caller:x}")
            except gdb.MemoryError:
                record("SOLICITUD nombre no disponible")
            return False
        if self.reg == "eax":
            value = int(frame.read_register("eax")) & 0xffffffff
            record(f"DECISION valor={value} permite_carga_inicial={int(value in (1, 2))}")
            return False
        obj = int(frame.read_register(self.reg)) & 0xffffffff
        flag = int.from_bytes(game.read_memory(obj+0xe8,4), "little")
        extra = ""
        if self.reg == "esi":
            extra = f" dato={int(frame.read_register('edx')) & 0xffffffff}"
        record(f"{self.label} objeto={obj:x} indicador={flag}{extra}")
        return False
eventos = os.environ["MODO"] == "eventos-vs"
experimental = eventos or os.environ["MODO"] == "banco-vs"
gdb.set_convenience_variable("eventos", gdb.Value(int(eventos)))
gdb.set_convenience_variable("experimental", gdb.Value(int(experimental)))
if not experimental:
    Monitor(0x7e1a70,"esp","SOLICITUD")
    Monitor(0x6dd1e3,"eax","DECISION")
if not eventos:
    Monitor(0x793212,"ebx","BANCO")
Monitor(0x7920ef,"esi","POSIBLE_VOZ")
record(f"Modo {os.environ['MODO']}. Juega una pelea local. Al volver al menú pulsa Ctrl+C en la terminal.")
end
if $experimental
    # Solo en la primera decisión. No escribir el modo almacenado.
    set $primera = 1
    set $activo = 0
    hbreak *0x6dd1e3
    commands
        silent
        set $activo = $primera && ($eax == 5)
        set $primera = 0
        python record(f"DECISION valor={int(gdb.parse_and_eval('$eax'))} prueba={int(gdb.parse_and_eval('$activo'))}")
        if $activo
            set $indice = 0
            set $eax = 2
        end
        continue
    end
    # La búsqueda itera por las entradas de audio del mismo objeto.
    hbreak *0x793106
    set $busqueda = $bpnum
    commands
        silent
        if $activo
            if $indice == 0
                set $objeto = $ebx
            end
            if $eax == 5 && $ebx == $objeto && $esi == $indice && $indice < 512
                if $indice == 0
                    python record("BUSQUEDA del banco iniciada")
                end
                set $eax = 2
                set $indice = $indice + 1
            else
                set $activo = 0
                python record("Fin de la intervención por cambio de contexto")
            end
        end
        continue
    end
    if $eventos
        # Reutilizar los dos puntos de carga para observar la cola de frases.
        hbreak *0x793212
        set $banco = $bpnum
        commands
            silent
            if $activo && $indice > 0 && $ebx == $objeto
                python record(f"BANCO objeto={int(gdb.parse_and_eval('$ebx')):x}")
                disable $busqueda $banco
                enable $entrada $salida
            end
            continue
        end
        hbreak *0x79269f
        set $entrada = $bpnum
        disable $entrada
        commands
            silent
            if $activo && $eax == 5 && $edi == $objeto
                set $eax = 2
                python record("EVENTO candidato")
            end
            continue
        end
        hbreak *0x791cee
        set $salida = $bpnum
        disable $salida
        commands
            silent
            if $activo && $eax == 5 && $edi == $objeto
                set $eax = 2
                python record("COLA procesada")
            end
            continue
        end
    end
end
handle SIGUSR1 SIGUSR2 SIGPIPE nostop noprint pass
continue
python record("Fin del diagnóstico")
detach
EOF_GDB
REGISTRO="$registro" MODO="$modo" gdb -nx -q -batch \
    -iex 'set auto-load off' -iex 'set debuginfod enabled off' \
    -iex 'set print thread-events off' -p "${procesos[0]}" -x "$guion"
if [[ ! -s "$registro" ]]; then
    echo "El diagnóstico no logró iniciar." >&2
    exit 1
fi
echo "Registro guardado en $registro"
