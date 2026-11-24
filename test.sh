#!/bin/sh
set -eu
export LC_ALL=C

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
build=$(mktemp -d "${TMPDIR:-/tmp}/lab4.XXXXXX")
trap 'rm -rf "$build"' EXIT

if [ -z "${JAVA_HOME:-}" ] && [ -x /usr/libexec/java_home ]; then
    JAVA_HOME=$(/usr/libexec/java_home -v 17)
    export JAVA_HOME
fi
java_cmd=${JAVA_HOME:+$JAVA_HOME/bin/}java

case ${1:-} in
    ''|--record) ;;
    *) printf 'Usage: %s [--record]\n' "$0" >&2; exit 2 ;;
esac

kotlinc "$root"/src/*.kt -Werror -jvm-target 17 -include-runtime -d "$build/lab4.jar"
"$java_cmd" -cp "$build/lab4.jar" CompilerKt "$root/examples/hello.lab" "$build/hello.bin"
"$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/hello.bin" > "$build/hello.out" 2> "$build/hello.trace"
printf 'Hello, world!\n' > "$build/expected.out"
cmp "$build/expected.out" "$build/hello.out"

for memory_size in 4096 0x20000; do
    "$java_cmd" -cp "$build/lab4.jar" CompilerKt "$root/examples/hello.lab" "$build/resized.bin" \
        --memory-size="$memory_size"
    "$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/resized.bin" --memory-size="$memory_size" \
        > "$build/resized.out" 2> "$build/resized.trace"
    cmp "$build/expected.out" "$build/resized.out"
done
rg -Fq '0x00004 - ' "$build/resized.bin.lst"
rg -Fq 'ST 0x20004' "$build/resized.bin.lst"
rg -Fq '@0x00004' "$build/resized.trace"
rg -Fq 'SP=0x20000' "$build/resized.trace"
rg -q 'ST 0x20004 .*out=0x48' "$build/resized.trace"

if "$java_cmd" -cp "$build/lab4.jar" CompilerKt "$root/examples/hello.lab" "$build/small.bin" \
    --memory-size=128 2> "$build/small-compile.log"; then
    printf 'Compiler accepted an image that exceeds RAM\n' >&2
    exit 1
fi
rg -Fq 'Program image exceeds RAM size' "$build/small-compile.log"
if "$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/hello.bin" --memory-size=128 \
    2> "$build/small-machine.log"; then
    printf 'Machine accepted an image that exceeds RAM\n' >&2
    exit 1
fi
rg -Fq 'Invalid image size' "$build/small-machine.log"

first_output_tick=$(awk '/ out=/{print $1; exit}' "$build/hello.trace")
"$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/hello.bin" "$((first_output_tick - 1))" \
    > "$build/paused.out" 2> "$build/paused.trace"
test ! -s "$build/paused.out"
rg -qx "Paused after $((first_output_tick - 1)) ticks" "$build/paused.trace"
"$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/hello.bin" "$first_output_tick" \
    > "$build/paused.out" 2> "$build/paused.trace"
printf H > "$build/expected-first.out"
cmp "$build/expected-first.out" "$build/paused.out"

cat > "$build/expression.lab" <<'SOURCE'
let a = 45;
let b = 2;
let c = 10;
put_byte(a + b * c);
put_byte(70 - b);
SOURCE
"$java_cmd" -cp "$build/lab4.jar" CompilerKt "$build/expression.lab" "$build/expression.bin"
"$java_cmd" -cp "$build/lab4.jar" MachineKt "$build/expression.bin" \
    > "$build/expression.out" 2> "$build/expression.trace"
printf AD > "$build/expected-expression.out"
cmp "$build/expected-expression.out" "$build/expression.out"
rg -Fqx '    put_byte((+ a (* b c)))' "$build/expression.bin.ast"

sh "$root/tests/memory.sh" "$build" "$java_cmd"
sh "$root/tests/stack.sh" "$build" "$java_cmd"
sh "$root/tests/pipeline.sh" "$build" "$java_cmd"
sh "$root/tests/pipeline-irq.sh" "$build" "$java_cmd"
sh "$root/tests/irq.sh" "$root" "$build" "$java_cmd"
sh "$root/tests/irq-handler.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/irq-handler.txt" "$build/irq-handler.txt"
sh "$root/tests/hello_user_name.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/hello_user_name.txt" "$build/hello_user_name.txt"

{
    printf '[source]\n'
    cat "$root/examples/hello.lab"
    printf '\n[ast]\n'
    cat "$build/hello.bin.ast"
    printf '\n[listing]\n'
    cat "$build/hello.bin.lst"
    printf '\n[binary bytes]\n'
    od -An -v -tx1 "$build/hello.bin" | awk 'NF { $1 = $1; print }'
    printf '\n[input]\n[]\n'
    printf '\n[output]\n'
    cat "$build/hello.out"
    printf '\n[trace: entry, first byte and halt]\n'
    sed -n "1,12p;$((first_output_tick - 5)),${first_output_tick}p" "$build/hello.trace"
    tail -n 9 "$build/hello.trace"
} > "$build/hello.txt"

if [ "${1:-}" = --record ]; then
    cat "$build/hello.txt"
else
    diff -u "$root/golden/hello.txt" "$build/hello.txt"
    printf 'Passed: hello, IRQ handler and hello_user_name goldens, tick boundary, arithmetic, AST, configurable RAM, word access, stack bounds, pipeline and input IRQ\n'
fi
