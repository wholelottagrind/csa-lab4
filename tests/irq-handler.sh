#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"

. "$root/tests/model.sh"
compile() { "$java_cmd" -cp lab4.jar CompilerKt "$@"; }

source_file="$root/examples/irq-handler.lab"
input_file="$root/examples/irq-handler.input"
compile "$source_file" irq-handler.bin
for mode in sequential pipeline; do
    case $mode in
        sequential) normal_output='A!'; first=10; second=37 ;;
        pipeline) normal_output='!A'; first=5; second=20 ;;
    esac
    run_model "$mode" irq-handler --input="$input_file"
    printf '%s' "$normal_output" >expected
    cmp expected "$mode/irq-handler.out"
    if [ "$mode" = sequential ]; then
        {
            printf '[source]\n'
            cat "$source_file"
            printf '\n[ast]\n'
            cat irq-handler.bin.ast
            printf '\n[listing]\n'
            cat irq-handler.bin.lst
            printf '\n[binary bytes]\n'
            od -An -v -tx1 irq-handler.bin | awk 'NF { $1 = $1; print }'
            printf '\n[input]\n'
            cat "$input_file"
            printf '\n[output]\n'
            cat "$mode/irq-handler.out"
            printf '\n\n[trace: interrupted assignment, input, nested call and return]\n'
            rg 'accept IRQ|in\[|out=|EX @[^ ]+ (ADDI|CALL|RET|IRET|STF|HALT) ' "$mode/irq-handler.trace"
        } >irq-handler.txt
    else
        sed -n '10,11p;30p;37p;41p' "$mode/irq-handler.trace" >pipeline/irq-handler.golden
        diff -u "$root/golden/irq-handler.pipeline.trace" pipeline/irq-handler.golden
    fi

    # A second byte arrives during the handler's ordinary procedure call.
    printf '%s 0x00\n%s 0xff\n' "$first" "$second" >two-bytes.input
    run_model "$mode" irq-handler --input=two-bytes.input
    printf '\000\377!' >expected
    cmp expected "$mode/irq-handler.out"
    test "$(rg -c 'EX[ =]@[^ ]+ IRET ' "$mode/irq-handler.trace")" -eq 2
done

# At 8 MiB the input port address itself no longer fits a signed LDI.
for size in 257 4096 0x800000; do
    compile "$source_file" irq-handler.bin --memory-size="$size"
    for mode in sequential pipeline; do
        run_model "$mode" irq-handler --memory-size="$size" --input="$input_file"
        case $mode in
            sequential) printf 'A!' >expected ;;
            pipeline) printf '!A' >expected ;;
        esac
        cmp expected "$mode/irq-handler.out"
        input_port=$(printf '0x%x' "$size")
        output_port=$(printf '0x%x' "$((size + 4))")
        rg -Fq "in[$input_port]=0x41" "$mode/irq-handler.trace"
        rg -q "EX[ =]@[^ ]+ ST $output_port .*out=0x41" "$mode/irq-handler.trace"
    done
done

printf '@input(a) {}\n@input(b) {}\n' >duplicate.lab
if compile duplicate.lab duplicate.bin 2>duplicate.err; then exit 1; fi
rg -Fq 'Duplicate input interrupt handler' duplicate.err
