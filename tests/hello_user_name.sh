#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"

source_file="$root/examples/hello_user_name.lab"
input_file="$root/examples/hello_user_name.input"
compile() { "$java_cmd" -cp lab4.jar CompilerKt "$@"; }
run() { "$java_cmd" -cp lab4.jar MachineKt "$@" >name.out 2>name.trace; }

compile "$source_file" name.bin
run name.bin --input="$input_file"
printf 'What is your name?\nHello, Alice!\n' >expected
cmp expected name.out
rg -q 'EX .* HALT ' name.trace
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
    cat name.out
    printf '\n[trace: arrivals, handler entry, port reads, shared writes and return]\n'
    rg 'arrival=|accept IRQ| in\[|EX .* (STBA|STWA|IRET|HALT) ' name.trace
} >hello_user_name.txt

# An empty name is ready even if LF arrives before the first fetch.
# A later byte interrupts the prompt and must leave the finished name intact.
printf '1 10\n240 88\n' >early.input
run name.bin --input=early.input
printf 'What is your name?\nHello, !\n' >expected
cmp expected name.out

# Fill the last slot, drop one excess byte, and still consume the terminator.
awk 'BEGIN { for (i=1; i<=33; i++) print 200*i,65; print 6800,10 }' >long.input
run name.bin 20000 --input=long.input
printf 'What is your name?\nHello, %s!\n' 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA' >expected
cmp expected name.out
test "$(rg -c 'write8\[' name.trace)" -eq 32

run name.bin 2000
printf 'What is your name?\n' >expected
cmp expected name.out
rg -qx 'Paused after 2000 ticks' name.trace

# Interrupt between setting the destination and storing the value.
cat >address.lab <<'SOURCE'
buffer result[4];
buffer scratch[4];
@input(byte) { store_word(scratch, byte); }
store_byte(result + 1, 33);
put_byte(load_byte(result + 1));
SOURCE
compile address.lab address.bin
run address.bin
tick=$(awk '/EX .* SETA / {print $1 + 1; exit}' name.trace)
printf '%s 65\n' "$tick" >address.input
run address.bin --input=address.input
printf '!' >expected
cmp expected name.out
rg -q 'STWA .*irq write32' name.trace

# Protect every byte of the IRQ vector, including unaligned offsets.
printf 'store_byte(3, 42);\n' >vector.lab
compile vector.lab vector.bin
if run vector.bin; then exit 1; fi
rg -Fq 'Input IRQ vector is read-only' name.trace
