// Stand-in for the Zydis disassembler's header, so the mod builds without fetching Zydis.
//
// UE4SS's headers include <Zydis/Zydis.h> for one struct (RC::ASM::Instruction) that only UE4SS itself uses.
// Nothing this mod compiles or calls depends on these two types beyond their names existing.
// To build against the real thing instead, pass its include folders to build.sh in ZYDIS_INCLUDE.
#pragma once

struct ZydisDecodedInstruction
{
};
struct ZydisDecodedOperand;
