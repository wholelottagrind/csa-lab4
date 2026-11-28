#!/bin/sh
set -eu
cd "$1"
java_cmd=$2
compile() { "$java_cmd" -cp lab4.jar CompilerKt memory.lab memory.bin "$@"; }
. "$3/tests/model.sh"

cat >memory.lab <<'SOURCE'
buffer prefix[1];
buffer value[4];
buffer suffix[1];
store_byte(prefix, 60);
store_byte(suffix, 62);
store_word(value, 0x44434241);
put_byte(load_byte(prefix));
put_byte(load_byte(value));
put_byte(load_byte(value + 1));
put_byte(load_byte(value + 2));
put_byte(load_byte(value + 3));
put_byte(load_byte(suffix));
if (load_word(value) - 0x44434241) { put_byte(63); }
SOURCE
compile
for mode in sequential pipeline; do
    run_model "$mode" memory
    printf '<ABCD>' >expected
    cmp expected "$mode/memory.out"
    rg -q 'STWAR .*write32\[0x[0-9a-f]*[159d]\]' "$mode/memory.trace"
done

for operation in 'put_byte(load_word(253));' 'store_word(253, 0);'; do
    printf '%s\n' "$operation" >memory.lab
    compile --memory-size=256
    for mode in sequential pipeline; do
        if run_model "$mode" memory --memory-size=256; then exit 1; fi
        rg -Fq 'Invalid word address: 0x0fd' "$mode/memory.trace"
    done
done

printf 'store_word(3, 0);\n' >memory.lab
compile
for mode in sequential pipeline; do
    if run_model "$mode" memory; then exit 1; fi
    rg -Fq 'Input IRQ vector is read-only' "$mode/memory.trace"
done

# Jump to byte 5, inside the JMP instruction.
printf '000000000500000b' | xxd -r -p >memory.bin
for mode in sequential pipeline; do
    if run_model "$mode" memory; then exit 1; fi
    rg -Fq 'Unaligned instruction address: 0x0005' "$mode/memory.trace"
done
