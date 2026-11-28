#!/bin/sh
set -eu
cd "$1"
java_cmd=$2

run() { "$java_cmd" -cp lab4.jar MachineKt pipe-irq.bin --mode=pipeline --input=pipe-irq.input "$@" >pipe-irq.out 2>pipe-irq.trace; }
line() { rg -q "^ *$1 $2" pipe-irq.trace; }
output() { printf '%s' "$1" >pipe-irq.expected && cmp pipe-irq.expected pipe-irq.out; }

# The taken JZ skips an invalid opcode. The handler overwrites both ACC and AR.
xxd -r >pipe-irq.bin <<'IMAGE'
0000: 0c00 0000  vector -> 0x000c
0004: 4000 000c  JZ 0x0040
0008: 0000 00ff  invalid opcode
000c: f0ff 0001  LDI 0xfff0
0010: 0000 0011  SETAR
0014: 0000 0003  LDB
0018: f4ff 0004  ST output
001c: 0000 0010  IRET
0040: f4ff 0001  LDI 0xfff4
0044: 0000 0011  SETAR
0048: 2100 0001  LDI 33 ('!')
004c: 0000 0013  STWAR
0050: 0000 0000  HALT
IMAGE

# Before and just after the first fetch, the oldest unexecuted instruction is JZ.
for tick in 1 2; do
    printf '%d 65\n' "$tick" >pipe-irq.input
    run
    line "$tick" 'IF=blocked\(CU:irq\) .*EX=- bus=IRQ read32\[0x0000\] .*PC=0x000c .*accept IRQ return=0x0004'
    line "$((tick + 9))" '.*EX=@0x001c IRET .*PC=0x0004 '
    line "$((tick + 12))" '.*EX=@0x0004 JZ 0x0040 .*PC=0x0040 '
    output 'A!'
done

# On the JZ edge EX supplies the target and the invalid instruction is flushed.
printf '3 65\n' >pipe-irq.input
run
line 3 'IF=blocked\(CU:irq\) ID=@0x0008 fault EX=@0x0004 JZ 0x0040 bus=- flush=irq .*PC=0x0040 '
line 4 '.*ID=- EX=- bus=IRQ read32\[0x0000\] .*accept IRQ return=0x0040'
line 16 '.*EX=@0x0040 LDI 65524 '
output 'A!'

# IRQ on SETAR, on LDI before STWAR, and on STWAR itself. The handler uses AR too.
for tick in 7 8 9; do
    printf '%d 65\n' "$tick" >pipe-irq.input
    run
    case $tick in
        7) resume=0x0048; instruction='LDI 33'; output 'A!' ;;
        8) resume=0x004c; instruction='STWAR'; output 'A!' ;;
        9) resume=0x0050; instruction='HALT'; output '!A'
           line 9 '.*EX=@0x004c STWAR bus=EX out=0x21 flush=irq' ;;
    esac
    line "$((tick + 1))" ".*bus=IRQ .*accept IRQ return=$resume"
    line "$((tick + 13))" ".*EX=@$resume $instruction "
    test "$(rg -c ' out=0x21 ' pipe-irq.trace)" -eq 1
done

# HALT wins over an arrival on its own EX edge.
printf '10 65\n' >pipe-irq.input
run
line 10 '.*EX=@0x0050 HALT .*flush=halt .*arrival=0x41'
output '!'

# A second byte arrives on the handler's LDB. If the FIFO was already full,
# the new arrival is dropped even though LDB is reading A on the same edge.
for initial in one two; do
    if [ "$initial" = one ]; then
        printf '8 65\n14 66\n' >pipe-irq.input
        event=arrival=0x42
    else
        printf '8 65\n8 66\n14 67\n' >pipe-irq.input
        event=overrun=0x43
    fi
    run
    line 14 ".*EX=@0x0014 LDB bus=EX in\[0xfff0\]=0x41 .* $event irq"
    line 18 '.*EX=@0x001c IRET .*flush=irq .*PC=0x004c ACC=33 '
    line 19 '.*ID=- EX=- bus=IRQ .*accept IRQ return=0x004c'
    line 31 '.*EX=@0x004c STWAR bus=EX out=0x21 '
    test "$(rg -c 'accept IRQ' pipe-irq.trace)" -eq 2
    output 'AB!'
done

# Main: LDI input, LDW, ST output, HALT. Handler: LDI input, LDB, ST output, IRET.
# An arrival on LDW can be read at once. Only a remaining byte requests an IRQ.
printf '%s\n' 14000000 f0ff0001 00000002 f4ff0004 00000000 \
    f0ff0001 00000003 f4ff0004 00000010 | xxd -r -p >pipe-irq.bin
printf '4 65\n' >pipe-irq.input
run
line 4 'IF=wait .*EX=@0x0008 LDW bus=EX in\[0xfff0\]=0x41 PC=.*arrival=0x41'
output 'A'
printf '4 66\n' >>pipe-irq.input
run
line 4 '.*EX=@0x0008 LDW bus=EX in\[0xfff0\]=0x41 flush=irq .*arrival=0x41 arrival=0x42'
line 5 '.*bus=IRQ .*accept IRQ return=0x000c'
output 'BA'

# At the last RAM word the handler jumps back to LDB. IF speculatively
# fetches the input port (0x40). The fault is flushed and LDB still reads A.
xxd -r >pipe-irq.bin <<'IMAGE'
0000: 3c00 0000  vector -> 0x3c
0004: 0000 0000  HALT
0010: 4000 0001  LDI 0x40
0014: 0000 0003  LDB
0018: 4400 0004  ST output
001c: 0000 0010  IRET
003c: 1000 000b  JMP 0x10
IMAGE
printf '1 65\n' >pipe-irq.input
run --memory-size=64
line 3 'IF=@0x40 ID=@0x3c JMP 0x10 EX=- bus=IF PC=0x44 '
line 4 '.*ID=@0x40 fault EX=@0x3c JMP 0x10 .*flush=redirect'
line 8 '.*EX=@0x14 LDB bus=EX in\[0x40\]=0x41 '
output 'A'

# Redirect the same JMP at 0x3c to the input port itself. The fault now reaches EX.
printf '003c: 4000 000b\n' | xxd -r - pipe-irq.bin
if run --memory-size=64; then exit 1; fi
rg -Fq 'Instruction at 0x40: Invalid word address: 0x40' pipe-irq.trace

# 0x04 JMP 0x40 puts a fetch fault in IF/ID. The IRQ on tick 5 saves that
# slot's PC. The handler at 0x10 reads A, then IRET retries the faulting fetch.
printf '%s\n' '0000: 1000 0000' '0004: 4000 000b' | xxd -r - pipe-irq.bin
printf '5 65\n' >pipe-irq.input
if run --memory-size=64; then exit 1; fi
line 4 'IF=@0x40 ID=- EX=- bus=IF PC=0x44 '
line 5 '.*ID=@0x40 fault EX=- bus=IRQ .*accept IRQ return=0x40'
rg -q 'EX=@0x14 LDB bus=EX in\[0x40\]=0x41' pipe-irq.trace
rg -q 'EX=@0x1c IRET .*flush=redirect .*PC=0x40 ' pipe-irq.trace
rg -Fq 'Instruction at 0x40: Invalid word address: 0x40' pipe-irq.trace

# A zero vector is invalid when an IRQ is accepted before the first HALT.
printf '%s\n' 00000000 00000000 | xxd -r -p >pipe-irq.bin
printf '1 65\n' >pipe-irq.input
if run; then exit 1; fi
rg -Fq 'Invalid input IRQ vector: 0x0000' pipe-irq.trace
