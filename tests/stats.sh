#!/bin/sh
set -eu
root=$1
cd "$2"
java_cmd=$3
. "$root/tests/model.sh"

check_stats() {
    image=$1
    retired=$2
    sequential_ticks=$3
    pipeline_ticks=$4
    shift 4
    for mode in sequential pipeline; do
        case $mode in
            sequential) ticks=$sequential_ticks ;;
            pipeline) ticks=$pipeline_ticks ;;
        esac
        run_model "$mode" "$image" --stats "$@"
        test "$(tail -1 "$mode/$image.trace")" = "ticks=$ticks retired=$retired"
        cmp expected-stats.out "$mode/$image.out"
    done
}

# Vector, LDI 5, ADDI 2, HALT. EX never needs the memory port.
printf '%s\n' 00000000 05000001 02000007 00000000 | xxd -r -p >straight.bin
: >expected-stats.out
check_stats straight 0 2 2 2
check_stats straight 3 9 5

"$java_cmd" -cp lab4.jar CompilerKt "$root/examples/pipeline-sum.lab" pipeline-sum.bin
printf B >expected-stats.out
check_stats pipeline-sum 132 396 239
printf 'Hello, world!\n' >expected-stats.out
check_stats hello 185 555 325

# Four instructions in main and four in the handler, including IRET.
printf 'A!' >expected-stats.out
check_stats irq 8 25 17 --input="$root/examples/irq.input"
