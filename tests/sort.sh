#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"
. "$root/tests/model.sh"

source_file="$root/examples/sort.lab"
input_file="$root/examples/sort.input"
"$java_cmd" -cp lab4.jar CompilerKt "$source_file" sort.bin
printf '\005\000\002\003\011\011' >expected-sort
printf '1 0\n' >empty.input
printf '\000' >expected-empty
printf '1 1\n251 255\n' >max-value.input
printf '\001\377' >expected-max-value

for mode in sequential pipeline; do
    for scenario in empty max-value; do
        run_model "$mode" sort 100000 --input="$scenario.input"
        cmp "expected-$scenario" "$mode/sort.out"
        rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/sort.trace"
    done
    run_model "$mode" sort 10000 --input="$input_file"
    cmp expected-sort "$mode/sort.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/sort.trace"
done

{
    printf '[source]\n'
    cat "$source_file"
    printf '\n[ast]\n'
    cat sort.bin.ast
    printf '\n[listing]\n'
    cat sort.bin.lst
    printf '\n[binary bytes]\n'
    od -An -v -tx1 sort.bin | awk 'NF { $1 = $1; print }'
    printf '\n[input]\n'
    cat "$input_file"
    printf '\n[output: hex bytes]\n'
    od -An -v -tx1 pipeline/sort.out | awk 'NF { $1 = $1; print }'
    printf '\n[trace: pipeline input, frequency updates, output and halt]\n'
    rg ' in\[| write8\[| out=|EX=@[^ ]+ HALT ' pipeline/sort.trace
} >sort.txt
