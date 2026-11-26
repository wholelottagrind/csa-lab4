# Run from the build directory. Images are shared, outputs belong to each mode.
run_model() {
    model_mode=$1
    model_image=$2
    shift 2
    "$java_cmd" -cp lab4.jar MachineKt "$model_image.bin" "--mode=$model_mode" "$@" \
        >"$model_mode/$model_image.out" 2>"$model_mode/$model_image.trace"
}
