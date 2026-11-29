#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"
. "$root/tests/model.sh"

source_file="$root/examples/cat.lab"
input_file="$root/examples/cat.input"
"$java_cmd" -cp lab4.jar CompilerKt "$source_file" cat.bin
for mode in sequential pipeline; do
    run_model "$mode" cat 89 --input="$input_file"
    printf O >expected
    cmp expected "$mode/cat.out"

    run_model "$mode" cat --input="$input_file"
    printf 'OK\n' >expected
    cmp expected "$mode/cat.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/cat.trace"
done

{
    printf '[source]\n'
    cat "$source_file"
    printf '\n[ast]\n'
    cat cat.bin.ast
    printf '\n[listing]\n'
    cat cat.bin.lst
    printf '\n[binary bytes]\n'
    od -An -v -tx1 cat.bin | awk 'NF { $1 = $1; print }'
    printf '\n[input]\n'
    cat "$input_file"
    printf '\n[output]\n'
    cat pipeline/cat.out
    printf '\n[trace: pipeline, NUL terminator and halt]\n'
    rg 'arrival=|accept IRQ| in\[| out=|EX=@[^ ]+ (IRET|HALT) ' pipeline/cat.trace
} >cat.txt

# NUL terminates even if another byte is already in the FIFO.
printf '1 0\n1 88\n' >empty.input
printf '10 255\n100 0\n100 88\n' >binary.input
printf '\377' >expected
for mode in sequential pipeline; do
    run_model "$mode" cat --input=empty.input
    test ! -s "$mode/cat.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/cat.trace"
    run_model "$mode" cat --input=binary.input
    cmp expected "$mode/cat.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/cat.trace"
done

# Echo more than 256 bytes with 256 bytes of RAM.
"$java_cmd" -cp lab4.jar CompilerKt "$source_file" small-cat.bin --memory-size=256
awk 'BEGIN { for (i = 0; i < 300; i++) print 10 + 90*i, 65 + i%26 }' >long.input
awk '{ printf "%c", $2 }' long.input >expected
printf '27010 0\n' >>long.input
for mode in sequential pipeline; do
    run_model "$mode" small-cat 27500 --memory-size=256 --input=long.input
    cmp expected "$mode/small-cat.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/small-cat.trace"
done
