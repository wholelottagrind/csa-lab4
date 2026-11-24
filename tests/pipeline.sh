#!/bin/sh
set -eu
cd "$1"
java_cmd=$2

# The vector and each instruction are four bytes in memory order.
image() { printf '%s\n' 00000000 "$@" | xxd -r -p >pipeline.bin; }
run() { "$java_cmd" -cp lab4.jar MachineKt pipeline.bin --mode=pipeline "$@" >pipeline.out 2>pipeline.trace; }
line() { rg -q "^ *$1 $2" pipeline.trace; }

# LDI 5, ADDI 2, HALT. ID passes the immediate; EX reads the updated ACC.
image 05000001 02000007 00000000
run
line 3 'IF=@0x000c ID=@0x0008 ADDI 2 EX=@0x0004 LDI 5 .*ACC=5 '
line 4 '.*EX=@0x0008 ADDI 2 .*ACC=7 '
line 5 'IF=@0x0014 .*EX=@0x000c HALT .*flush=halt .*PC=0x0014 ACC=7 '
test "$(wc -l <pipeline.trace)" -eq 5
test "$(rg -c ' EX=@' pipeline.trace)" -eq 3

# ADJSP -4, LDF [SP+0], ADDI 2, ADDI 3, HALT. The stack word starts at zero.
image fcffff0f 00000005 02000007 03000007 00000000
run
line 4 'IF=wait ID=@0x000c ADDI 2 EX=@0x0008 LDF \[SP\+0\] bus=EX read32\[0xffec\] PC=0x0010'
line 5 'IF=@0x0010 ID=- EX=@0x000c ADDI 2 bus=IF .*ACC=2 '
line 6 'IF=@0x0014 ID=@0x0010 ADDI 3 EX=- bus=IF '
line 8 '.*EX=@0x0014 HALT .*ACC=5 '

# LDI 65, ST 0xfff4, ADDI 1, ST 0xfff4, HALT.
# A write to MMIO takes the same port. Each ST outputs its byte exactly once.
image 41000001 f4ff0004 01000007 f4ff0004 00000000
run
line 4 'IF=wait ID=@0x000c ADDI 1 EX=@0x0008 ST 0xfff4 bus=EX out=0x41 PC=0x0010'
printf AB >pipeline.expected
cmp pipeline.expected pipeline.out

# 0x0004  JZ 0x0010
# 0x0008  ST 0xfff4
# 0x000c  invalid opcode 0xff
# 0x0010  LDI 65
# 0x0014  JZ 0x0024
# 0x0018  ST 0xfff4
# 0x001c  JMP 0x0020
# 0x0020  HALT
# The first JZ skips an ST. The second falls through to ST. JMP targets its successor.
image 1000000c f4ff0004 000000ff 41000001 2400000c f4ff0004 2000000b 00000000
run
printf A >pipeline.expected
cmp pipeline.expected pipeline.out
line 3 '.*ID=@0x0008 ST 0xfff4 EX=@0x0004 JZ 0x0010 .*flush=redirect .*PC=0x0010'
rg -q 'EX=@0x0014 JZ 0x0024 bus=IF .* PC=0x0020' pipeline.trace
rg -q 'EX=@0x001c JMP 0x0020 .*flush=redirect .*PC=0x0020' pipeline.trace

# 0x0004  LDI 65
# 0x0008  CALL 0x0018
# 0x000c  ST 0xfff4
# 0x0010  HALT
# 0x0014  invalid opcode 0xff
# 0x0018  ADDI 1
# 0x001c  RET
# 0x0020  ST 0xfff4
# CALL saves 0x000c. RET skips a speculative ST and returns to the real one.
image 41000001 1800000d f4ff0004 00000000 000000ff 01000007 0000000e f4ff0004
run
printf B >pipeline.expected
cmp pipeline.expected pipeline.out
rg -q 'EX=@0x0008 CALL 0x0018 bus=EX write32\[0xffec\]=12 flush=redirect' pipeline.trace
rg -q 'EX=@0x001c RET bus=EX read32\[0xffec\] flush=redirect .*PC=0x000c' pipeline.trace

# 0x04  JMP 0x0c
# 0x08  invalid opcode 0xff
# 0x0c  HALT
# Invalid opcode behind JMP, then an invalid speculative fetch behind the last HALT.
image 0c00000b 000000ff 00000000
run --memory-size=16
line 3 'IF=@0x0c ID=@0x08 fault EX=@0x04 JMP 0x0c .*flush=redirect'
line 5 'IF=@0x10 ID=@0x0c HALT EX=- bus=IF PC=0x14 '
line 6 'IF=blocked\(CU:fetch-fault\) ID=@0x10 fault EX=@0x0c HALT bus=- flush=halt IF/ID=- ID/EX=- PC=0x14 '
test "$(wc -l <pipeline.trace)" -eq 6

# 0x0004  JMP 0x0005
# The unaligned target causes a fetch fault that reaches EX two ticks later.
image 0500000b
if run; then exit 1; fi
line 4 'IF=@0x0005 ID=- EX=- bus=IF PC=0x0009 '
line 5 'IF=blocked\(CU:fetch-fault\) ID=@0x0005 fault EX=- bus=- PC=0x0009 '
test "$(rg -c '^ *[0-9]+ IF=' pipeline.trace)" -eq 5
rg -Fq 'Instruction at 0x0005: Unaligned instruction address: 0x0005' pipeline.trace

# Invalid opcode 0xff. The first instruction causes a decode fault that reaches EX.
image 000000ff
if run; then exit 1; fi
line 2 '.*ID=@0x0004 fault EX=- '
rg -Fq 'Instruction at 0x0004: Unknown opcode: 0xff' pipeline.trace

# LDI 20, SETA, LDI 2, STBA, ADDI 1, HALT.
# STBA changes the low byte of the following ADDI from 1 to 2.
image 14000001 00000011 02000001 00000012 01000007 00000000
run
line 6 'IF=wait ID=@0x0014 ADDI 1 EX=@0x0010 STBA .*flush=refetch .*PC=0x0014'
line 9 '.*EX=@0x0014 ADDI 2 .*ACC=4 '

# LDI 19, SETA, LDI 512, STWA, ADDI 1, HALT.
# STWA writes 00 02 00 00 at 0x13..0x16. The ADDI opcode at 0x17 survives.
image 13000001 00000011 00020001 00000013 01000007 00000000
run
line 6 '.*EX=@0x0010 STWA bus=EX write32\[0x0013\]=512 flush=refetch .*PC=0x0014'
line 9 '.*EX=@0x0014 ADDI 2 .*ACC=514 '

# LDI 16, SETA, LDI 512, STWA, ADDI 1, HALT.
# The same write at 0x10..0x13 ends just before ADDI; ID can advance.
image 10000001 00000011 00020001 00000013 01000007 00000000
run
line 6 'IF=wait ID=@0x0014 ADDI 1 EX=@0x0010 STWA bus=EX write32\[0x0010\]=512 PC=0x0018'
line 7 '.*EX=@0x0014 ADDI 1 .*ACC=513 '

# Reuse the preceding image. The nonempty input schedule is rejected before the first fetch.
printf '1 65\n' >pipeline.input
if run --input=pipeline.input; then exit 1; fi
rg -Fq 'Pipeline mode does not yet support an input schedule' pipeline.trace
