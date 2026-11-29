#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"
. "$root/tests/model.sh"

source_file="$root/examples/add64.lab"
input_file="$root/examples/add64.input"
"$java_cmd" -cp lab4.jar CompilerKt "$source_file" add64.bin

# High words 2 and 3, low words 255 and 2. Carry stops at byte 1.
printf '%s\n' 255 0 0 0 2 0 0 0 2 0 0 0 3 0 0 0 |
    awk '{print 1 + (NR-1)*200, $1}' >partial.input
printf '\001\001\000\000\005\000\000\000' >expected-partial
# All 64 result bits wrap to zero.
printf '%s\n' 255 255 255 255 255 255 255 255 1 0 0 0 0 0 0 0 |
    awk '{print 1 + (NR-1)*200, $1}' >wrap.input
printf '\000\000\000\000\000\000\000\000' >expected-wrap
printf '\000\000\000\000\001\000\000\000' >expected-add64

for mode in sequential pipeline; do
    for scenario in partial wrap; do
        run_model "$mode" add64 --input="$scenario.input"
        cmp "expected-$scenario" "$mode/add64.out"
        rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/add64.trace"
    done
    run_model "$mode" add64 --input="$input_file"
    cmp expected-add64 "$mode/add64.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/add64.trace"
done

{
    printf '[source]\n'
    cat "$source_file"
    printf '\n[ast]\n'
    cat add64.bin.ast
    printf '\n[listing]\n'
    cat add64.bin.lst
    printf '\n[binary bytes]\n'
    od -An -v -tx1 add64.bin | awk 'NF { $1 = $1; print }'
    printf '\n[input]\n'
    cat "$input_file"
    printf '\n[output: hex bytes]\n'
    od -An -v -tx1 pipeline/add64.out | awk 'NF { $1 = $1; print }'
    printf '\n[trace: pipeline byte sums, result and halt]\n'
    rg -v ' irq$' pipeline/add64.trace |
        rg 'STWAR bus=EX|STBAR bus=EX| out=|flush=halt'
} >add64.txt
