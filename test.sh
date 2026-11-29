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
cd "$build"
mkdir sequential pipeline
. "$root/tests/model.sh"
compile() { "$java_cmd" -cp lab4.jar CompilerKt "$@"; }
compile "$root/examples/hello.lab" hello.bin
cat > "$build/expression.lab" <<'SOURCE'
let a = 45;
let b = 2;
let c = 10;
put_byte(a + b * c);
put_byte(70 - b);
SOURCE
compile expression.lab expression.bin
rg -Fqx '    put_byte((+ a (* b c)))' expression.bin.ast
printf 'Hello, world!\n' >expected.out
printf AD >expected-expression.out
printf H >expected-first.out

for mode in sequential pipeline; do
    run_model "$mode" expression
    cmp expected-expression.out "$mode/expression.out"
    run_model "$mode" hello
    cmp expected.out "$mode/hello.out"
    first_output_tick=$(awk '/ out=/{print $1; exit}' "$mode/hello.trace")
    for limit in "$((first_output_tick - 1))" "$first_output_tick"; do
        "$java_cmd" -cp lab4.jar MachineKt hello.bin "$limit" "--mode=$mode" \
            >"$mode/paused.out" 2>"$mode/paused.trace"
        rg -qx "Paused after $limit ticks" "$mode/paused.trace"
        test "$(awk '/^ *[0-9]+ /{last=$1} END{print last}' "$mode/paused.trace")" -eq "$limit"
        if [ "$limit" -eq "$first_output_tick" ]; then
            cmp expected-first.out "$mode/paused.out"
        else
            test ! -s "$mode/paused.out"
        fi
    done
    if "$java_cmd" -cp lab4.jar MachineKt hello.bin "--mode=$mode" --memory-size=128 2>"$mode/small.trace"; then exit 1; fi
    rg -Fq 'Invalid image size' "$mode/small.trace"
done

"$java_cmd" -cp lab4.jar MachineKt hello.bin >default.out 2>default.trace
cmp pipeline/hello.out default.out
cmp pipeline/hello.trace default.trace

if "$java_cmd" -cp lab4.jar MachineKt hello.bin --mode=unknown 2>mode.err; then exit 1; fi
rg -Fq 'Unknown execution mode: unknown' mode.err
if "$java_cmd" -cp lab4.jar MachineKt hello.bin --mode=sequential --mode=pipeline 2>mode.err; then exit 1; fi
rg -Fq 'Specify --mode only once' mode.err

for memory_size in 4096 0x20000; do
    compile "$root/examples/hello.lab" resized.bin --memory-size="$memory_size"
    for mode in sequential pipeline; do
        run_model "$mode" resized --memory-size="$memory_size"
        cmp expected.out "$mode/resized.out"
    done
done
rg -Fq '0x00004 - ' resized.bin.lst
rg -Fq 'ST 0x20004' resized.bin.lst
for mode in sequential pipeline; do
    rg -Fq '@0x00004' "$mode/resized.trace"
    rg -Fq 'SP=0x20000' "$mode/resized.trace"
    rg -q 'ST 0x20004 .*out=0x48' "$mode/resized.trace"
done
if compile "$root/examples/hello.lab" small.bin --memory-size=128 2>small-compile.log; then exit 1; fi
rg -Fq 'Program image exceeds RAM size' small-compile.log

sh "$root/tests/cat.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/cat.txt" "$build/cat.txt"
sh "$root/tests/sort.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/sort.txt" "$build/sort.txt"
sh "$root/tests/add64.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/add64.txt" "$build/add64.txt"
sh "$root/tests/memory.sh" "$build" "$java_cmd" "$root"
sh "$root/tests/stack.sh" "$build" "$java_cmd" "$root"
sh "$root/tests/pipeline.sh" "$build" "$java_cmd"
sh "$root/tests/pipeline-irq.sh" "$build" "$java_cmd"
xxd -r "$root/examples/irq.hex" irq.bin
for mode in sequential pipeline; do
    sh "$root/tests/irq.sh" "$root" "$build" "$java_cmd" "$mode"
done
sh "$root/tests/irq-handler.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/irq-handler.txt" "$build/irq-handler.txt"
sh "$root/tests/hello_user_name.sh" "$root" "$build" "$java_cmd"
diff -u "$root/golden/hello_user_name.txt" "$build/hello_user_name.txt"

sed -n '1,3p;28,30p;325p' pipeline/hello.trace >pipeline/hello.golden
diff -u "$root/golden/hello.pipeline.trace" pipeline/hello.golden
first_output_tick=$(awk '/ out=/{print $1; exit}' sequential/hello.trace)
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
    cat sequential/hello.out
    printf '\n[trace: entry, first byte and halt]\n'
    sed -n "1,12p;$((first_output_tick - 5)),${first_output_tick}p" sequential/hello.trace
    tail -n 9 sequential/hello.trace
} > "$build/hello.txt"

sh "$root/tests/stats.sh" "$root" "$build" "$java_cmd"

if [ "${1:-}" = --record ]; then
    cat "$build/hello.txt"
else
    diff -u "$root/golden/hello.txt" "$build/hello.txt"
    printf 'Passed in sequential and pipeline modes: cat, sort, add64, hello, IRQ handler and hello_user_name goldens, tick boundary, arithmetic, AST, configurable RAM, word access, stack bounds, pipeline, input IRQ and execution statistics\n'
fi
