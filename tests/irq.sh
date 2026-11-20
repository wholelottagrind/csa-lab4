#!/bin/sh
set -eu
root=$1
build=$2
java_cmd=$3
cd "$build"
xxd -r "$root/examples/irq.hex" irq.bin

run_irq() {
    "$java_cmd" -cp lab4.jar MachineKt irq.bin "$@" >irq.out 2>irq.trace
}

run_irq --input="$root/examples/irq.input"
printf 'A!' >expected
cmp expected irq.out
rg -q '^ *5 ID @0x0008 .*arrival=0x41' irq.trace
rg -q '^ *6 EX @0x0008 JMP 0x0010 .*PC=0x0010 ACC=33' irq.trace
rg -q '^ *7 IRQ @0x0010 accept IRQ .*PC=0x0018 ACC=33 .*irq read32\[0x0000\]' irq.trace
rg -q '^ *13 EX @0x001c LDB .*ACC=65 .*irq in\[0xfff0\]=0x41' irq.trace
rg -q '^ *19 EX @0x0024 IRET .*PC=0x0010 ACC=33 SP=0xfff0 irq$' irq.trace
rg -q '^ *22 EX @0x0010 ST .*out=0x21$' irq.trace
rg -q '^ *25 EX @0x0014 HALT' irq.trace

# A second byte arrives during the handler. The full device drops the third.
printf '5 65\n10 66\n10 67\n' >burst.input
run_irq --input=burst.input
printf 'AB!' >expected
cmp expected irq.out
rg -q '^ *10 EX .*arrival=0x42 overrun=0x43 irq' irq.trace
rg -q '^ *20 IRQ @0x0010 ' irq.trace
test "$(rg -c 'accept IRQ' irq.trace)" -eq 2

# Fetch, decode and execute of a store all finish before the next IRQ entry.
for tick in 7 8 9; do
    printf '%s 65\n' "$tick" >store.input
    run_irq --input=store.input
    if [ "$tick" -eq 7 ]; then
        printf 'A!' >expected
    else
        printf '!A' >expected
    fi
    cmp expected irq.out
done

# Exercise word access to the input register using relocated ports (4 KiB RAM).
printf '%s\n' '0000000c: 0410 0004' '00000010: 0410 0004' '00000018: 0010 0001' \
    '0000001c: 0000 0002' '00000020: 0410 0004' | xxd -r - irq.bin
run_irq --memory-size=4096 --input="$root/examples/irq.input"
printf 'A!' >expected
cmp expected irq.out
rg -q 'LDW .*irq in\[0x1000\]=0x41' irq.trace

if "$java_cmd" -cp lab4.jar MachineKt hello.bin --input="$root/examples/irq.input" 2>error; then
    exit 1
fi
rg -Fq 'Invalid input IRQ vector' error
printf '5 65\n3 66\n' >invalid.input
if run_irq --input=invalid.input; then exit 1; fi
rg -Fq 'Input ticks must be nondecreasing' irq.trace
printf '5 256\n' >invalid.input
if run_irq --input=invalid.input; then exit 1; fi
rg -Fq 'expected a positive tick and a byte' irq.trace
printf '00000004: 0000 0010\n' | xxd -r - irq.bin
if run_irq; then exit 1; fi
rg -Fq 'IRET outside an interrupt handler' irq.trace

# ST 0 attempts to overwrite the vector loaded from the image.
printf '00000004: 0000 0004\n' | xxd -r - irq.bin
if run_irq; then exit 1; fi
rg -Fq 'Input IRQ vector is read-only' irq.trace
