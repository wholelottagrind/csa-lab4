#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"

source_file="$root/examples/hello_user_name.lab"
input_file="$root/examples/hello_user_name.input"
compile() { "$java_cmd" -cp lab4.jar CompilerKt "$@"; }
. "$root/tests/model.sh"

compile "$source_file" name.bin

# Interrupt between setting the destination and storing the value.
cat >address.lab <<'SOURCE'
buffer result[4];
buffer scratch[4];
@input(byte) { store_word(scratch, byte); }
store_byte(result + 1, 33);
put_byte(load_byte(result + 1));
SOURCE
compile address.lab address.bin

# Protect every byte of the IRQ vector, including unaligned offsets.
printf 'store_byte(3, 42);\n' >vector.lab
compile vector.lab vector.bin

for mode in sequential pipeline; do
    run_model "$mode" name --input="$input_file"
    printf 'What is your name?\nHello, Alice!\n' >expected
    cmp expected "$mode/name.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/name.trace"
    if [ "$mode" = sequential ]; then
        {
            printf '[source]\n'
            cat "$source_file"
            printf '\n[ast]\n'
            cat name.bin.ast
            printf '\n[listing]\n'
            cat name.bin.lst
            printf '\n[binary bytes]\n'
            od -An -v -tx1 name.bin | awk 'NF { $1 = $1; print }'
            printf '\n[input]\n'
            cat "$input_file"
            printf '\n[output]\n'
            cat "$mode/name.out"
            printf '\n[trace: arrivals, handler entry, port reads, shared writes and return]\n'
            rg 'arrival=|accept IRQ| in\[|EX .* (STBAR|STWAR|IRET|HALT) ' "$mode/name.trace"
        } >hello_user_name.txt
    else
        sed -n '999,1000p;1004p;1066p;2425p' "$mode/name.trace" >pipeline/name.golden
        diff -u "$root/golden/hello_user_name.pipeline.trace" pipeline/name.golden
    fi

    # An empty name is ready even if LF arrives before the first fetch.
    # A later byte interrupts the prompt and must leave the finished name intact.
    printf '1 10\n240 88\n' >early.input
    run_model "$mode" name --input=early.input
    printf 'What is your name?\nHello, !\n' >expected
    cmp expected "$mode/name.out"

    # Fill the last slot, drop one excess byte, and still consume the terminator.
    awk 'BEGIN { for (i=1; i<=33; i++) print 200*i,65; print 6800,10 }' >long.input
    run_model "$mode" name 20000 --input=long.input
    printf 'What is your name?\nHello, %s!\n' 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA' >expected
    cmp expected "$mode/name.out"
    test "$(rg -c 'write8\[' "$mode/name.trace")" -eq 32

    run_model "$mode" name 2000
    printf 'What is your name?\n' >expected
    cmp expected "$mode/name.out"
    rg -qx 'Paused after 2000 ticks' "$mode/name.trace"

    # SETAR at 0x0010 retires on sequential tick 12 and pipeline tick 6.
    case $mode in
        sequential) tick=13; resumed=46 ;;
        pipeline) tick=6; resumed=26 ;;
    esac
    printf '%s 65\n' "$tick" >address.input
    run_model "$mode" address --input=address.input
    printf '!' >expected
    cmp expected "$mode/address.out"
    rg -q "^ *$resumed .*EX[ =]@0x0014 LDI 33 " "$mode/address.trace"
    rg -q 'STWAR .*irq write32|STWAR .*write32.* irq$' "$mode/address.trace"

    if run_model "$mode" vector; then exit 1; fi
    rg -Fq 'Input IRQ vector is read-only' "$mode/vector.trace"
done
