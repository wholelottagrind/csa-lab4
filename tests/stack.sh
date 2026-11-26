#!/bin/sh
set -eu
cd "$1"
java_cmd=$2
compile() { "$java_cmd" -cp lab4.jar CompilerKt stack.lab stack.bin "$@"; }
. "$3/tests/model.sh"

# An image can fill RAM when the program uses no stack.
: >stack.lab
compile --memory-size=16
for mode in sequential pipeline; do
    run_model "$mode" stack --memory-size=16
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/stack.trace"
done

# main uses 4 bytes. square uses 12 (argument, temporary, local), CALL uses 4.
cat >stack.lab <<'SOURCE'
fn square(x) { let y = x * x; put_byte(y); }
fn echo(x) { put_byte(x); }
let x = 8;
square(x);
SOURCE
compile
image_size=$(wc -c <stack.bin)
compile --memory-size="$((image_size + 20))"
for mode in sequential pipeline; do
    run_model "$mode" stack --memory-size="$((image_size + 20))"
    printf '@' >expected
    cmp expected "$mode/stack.out"
done
if compile --memory-size="$((image_size + 16))" 2>stack.err; then exit 1; fi
rg -Fq 'Stack needs 20 bytes, only 16 available' stack.err

# With no procedures, reserve only main's frame. The image ends on an odd byte.
printf 'buffer prefix[1]; let x = 65; put_byte(x);\n' >stack.lab
compile
image_size=$(wc -c <stack.bin)
if compile --memory-size="$((image_size + 3))" 2>stack.err; then exit 1; fi
rg -Fq 'Stack needs 4 bytes, only 3 available' stack.err
compile --memory-size="$((image_size + 4))"
for mode in sequential pipeline; do
    run_model "$mode" stack --memory-size="$((image_size + 4))"
    printf A >expected
    cmp expected "$mode/stack.out"
    stack_floor=$(printf '%x' "$image_size")
    rg -q "EX[ =]@[^ ]+ ADJSP -4 .*SP=0x0*${stack_floor}$" "$mode/stack.trace"
done

# One call fits exactly. A second call encounters the image at runtime.
cat >stack.lab <<'SOURCE'
fn inner(x) { put_byte(x); }
fn outer(x) { inner(x); }
outer(65);
SOURCE
compile
image_size=$(wc -c <stack.bin)
compile --memory-size="$((image_size + 8))"
for mode in sequential pipeline; do
    if run_model "$mode" stack --memory-size="$((image_size + 8))"; then exit 1; fi
    rg -Fq 'Invalid stack pointer' "$mode/stack.trace"
done

# With 257 bytes of RAM, the outer return address occupies bytes 253..256.
compile --memory-size=257
for mode in sequential pipeline; do
    run_model "$mode" stack --memory-size=257
    printf A >expected
    cmp expected "$mode/stack.out"
    rg -q 'EX[ =]@[^ ]+ HALT ' "$mode/stack.trace"
done

# ADJSP -1 leaves only one byte for RET.
printf '00000000 ffffff0f 0000000e\n' | xxd -r -p >stack.bin
for mode in sequential pipeline; do
    if run_model "$mode" stack --memory-size=257; then exit 1; fi
    rg -q 'EX[ =]@[^ ]+ ADJSP -1 .*SP=0x100$' "$mode/stack.trace"
    rg -Fq 'Return address missing from stack' "$mode/stack.trace"
done
