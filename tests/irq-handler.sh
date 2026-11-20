#!/bin/sh
set -eu
root=$1
java_cmd=$3
cd "$2"

compile() {
    "$java_cmd" -cp lab4.jar CompilerKt "$@"
}

run() {
    "$java_cmd" -cp lab4.jar MachineKt irq-handler.bin "$@" >irq-handler.out 2>irq-handler.trace
}

source_file="$root/examples/irq-handler.lab"
input_file="$root/examples/irq-handler.input"
compile "$source_file" irq-handler.bin
run --input="$input_file"
printf 'A!' >expected
cmp expected irq-handler.out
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
    cat irq-handler.out
    printf '\n\n[trace: interrupted assignment, input, nested call and return]\n'
    rg 'accept IRQ|in\[|out=|EX @[^ ]+ (ADDI|CALL|RET|IRET|STF|HALT) ' irq-handler.trace
} >irq-handler.txt

# A second byte arrives during the handler's ordinary procedure call.
printf '10 0x00\n37 0xff\n' >two-bytes.input
run --input=two-bytes.input
printf '\000\377!' >expected
cmp expected irq-handler.out
test "$(rg -c 'EX .* IRET ' irq-handler.trace)" -eq 2

# At 8 MiB the input port address itself no longer fits a signed LDI.
for size in 257 4096 0x800000; do
    compile "$source_file" irq-handler.bin --memory-size="$size"
    run --memory-size="$size" --input="$input_file"
    printf 'A!' >expected
    cmp expected irq-handler.out
    input_port=$(printf '0x%x' "$size")
    output_port=$(printf '0x%x' "$((size + 4))")
    rg -Fq "in[$input_port]=0x41" irq-handler.trace
    rg -q "EX .* ST $output_port .*out=0x41" irq-handler.trace
done

printf '@input(a) {}\n@input(b) {}\n' >duplicate.lab
if compile duplicate.lab duplicate.bin 2>duplicate.err; then exit 1; fi
rg -Fq 'Duplicate input interrupt handler' duplicate.err
