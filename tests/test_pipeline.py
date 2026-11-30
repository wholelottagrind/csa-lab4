import unittest

from support import machine_code, run


class Pipeline(unittest.TestCase):
    def test_add_reads_the_accumulator_written_on_the_previous_tick(self) -> None:
        result = run(machine_code("LDI 5", "ADDI 2", "HALT"))
        result.at(3, fetch="0x000c", decode="0x0008 ADDI 2", execute="0x0004 LDI 5", acc=5)
        result.at(4, execute="0x0008 ADDI 2", acc=7)
        result.at(5, fetch="0x0014", execute="0x000c HALT", flush="halt", pc="0x0014", acc=7)
        self.assertEqual(len(result.ticks), 5)
        self.assertEqual(result.log.count(" EX=@"), 3)

    def test_stack_read_stalls_fetch_for_one_tick(self) -> None:
        result = run(machine_code("ADJSP -4", "LDF 0", "ADDI 2", "ADDI 3", "HALT"))
        result.at(4, "read32[0xffec]", fetch="wait", decode="0x000c ADDI 2",
                  execute="0x0008 LDF [SP+0]", bus="EX", pc="0x0010")
        result.at(5, fetch="0x0010", decode="-", execute="0x000c ADDI 2", bus="IF", acc=2)
        result.at(6, fetch="0x0014", decode="0x0010 ADDI 3", execute="-", bus="IF")
        result.at(8, execute="0x0014 HALT", acc=5)

    def test_port_stall_does_not_repeat_an_output(self) -> None:
        result = run(machine_code("LDI 65", "ST 0xfff4", "ADDI 1", "ST 0xfff4", "HALT"))
        result.at(4, "out=0x41", fetch="wait", decode="0x000c ADDI 1", execute="0x0008 ST 0xfff4",
                  bus="EX", pc="0x0010")
        self.assertEqual(result.output, b"AB")

    def test_taken_branch_discards_the_speculative_store(self) -> None:
        program = machine_code("JZ 0x10", "ST 0xfff4", "INVALID", "LDI 65",
                               "JZ 0x24", "ST 0xfff4", "JMP 0x20", "HALT")
        result = run(program)
        result.at(3, decode="0x0008 ST 0xfff4", execute="0x0004 JZ 0x0010", flush="redirect",
                  pc="0x0010")
        result.contains(execute="0x0014 JZ 0x0024", bus="IF", pc="0x0020")
        result.contains(execute="0x001c JMP 0x0020", flush="redirect", pc="0x0020")
        self.assertEqual(result.output, b"A")

    def test_return_resumes_at_the_store_after_call(self) -> None:
        program = machine_code("LDI 65", "CALL 0x18", "ST 0xfff4", "HALT",
                               "INVALID", "ADDI 1", "RET", "ST 0xfff4")
        result = run(program)
        result.contains("write32[0xffec]=12", execute="0x0008 CALL 0x0018", bus="EX", flush="redirect")
        result.contains("read32[0xffec]", execute="0x001c RET", bus="EX", flush="redirect", pc="0x000c")
        self.assertEqual(result.output, b"B")

    def test_jump_and_halt_discard_younger_faults(self) -> None:
        result = run(machine_code("JMP 12", "INVALID", "HALT"), memory_size=16)
        result.at(3, fetch="0x0c", decode="0x08 fault", execute="0x04 JMP 0x0c", flush="redirect")
        result.at(5, fetch="0x10", decode="0x0c HALT", execute="-", bus="IF", pc="0x14")
        result.at(6, "IF/ID=- ID/EX=-", fetch="blocked(CU:fetch-fault)", decode="0x10 fault",
                  execute="0x0c HALT", bus="-", flush="halt", pc="0x14")
        self.assertEqual(len(result.ticks), 6)

    def test_unaligned_jump_fault_reaches_execute(self) -> None:
        result = run(machine_code("JMP 5"), error="Instruction at 0x0005: Unaligned instruction address: 0x0005")
        result.at(4, fetch="0x0005", decode="-", execute="-", bus="IF", pc="0x0009")
        result.at(5, fetch="blocked(CU:fetch-fault)", decode="0x0005 fault", execute="-", bus="-",
                  pc="0x0009")
        self.assertEqual(len(result.ticks), 5)

    def test_invalid_opcode_fault_reaches_execute(self) -> None:
        result = run(machine_code("INVALID"), error="Instruction at 0x0004: Unknown opcode: 0xff")
        result.at(2, decode="0x0004 fault", execute="-")

    def test_overwriting_the_next_instruction_refetches_it(self) -> None:
        for store, address, value, expected_acc in [
            ("STBAR", 0x14, 2, 4),
            ("STWAR", 0x13, 512, 514),
        ]:
            with self.subTest(store=store):
                program = machine_code(f"LDI {address}", "SETAR", f"LDI {value}", store, "ADDI 1", "HALT")
                result = run(program)
                result.at(6, fetch="wait", decode="0x0014 ADDI 1", execute=f"0x0010 {store}", bus="EX",
                          flush="refetch", pc="0x0014")
                if store == "STWAR":
                    result.at(6, "write32[0x0013]=512")
                result.at(9, execute="0x0014 ADDI 2", acc=expected_acc)

    def test_store_ending_before_the_next_instruction_allows_decode_to_advance(self) -> None:
        program = machine_code("LDI 16", "SETAR", "LDI 512", "STWAR", "ADDI 1", "HALT")
        result = run(program)
        result.at(6, "write32[0x0010]=512", fetch="wait", decode="0x0014 ADDI 1",
                  execute="0x0010 STWAR", bus="EX", flush=None, pc="0x0018")
        result.at(7, execute="0x0014 ADDI 1", acc=513)
