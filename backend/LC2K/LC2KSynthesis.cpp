// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "LC2K.h"
#include "LC2KRecipes.h"
#include "llvm/ADT/STLExtras.h"
#include "llvm/CodeGen/MachineFunctionPass.h"
#include "llvm/CodeGen/MachineInstrBuilder.h"
#include "llvm/CodeGen/MachineRegisterInfo.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/InlineAsm.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/CommandLine.h"
#include "llvm/Support/FormatVariadic.h"
#include "llvm/Support/JSON.h"
#include <algorithm>
#include <limits>
#include <utility>

using namespace llvm;
namespace {
enum Policy { Disabled, CountFirst, RegisterFirst };
cl::opt<Policy> Mode(
    "lc2k-synthesis", cl::init(Disabled),
    cl::values(clEnumValN(Disabled, "off", "Week 1 subset"),
               clEnumValN(CountFirst, "count-first", "Rank by length, then demand"),
               clEnumValN(RegisterFirst, "register-first", "Rank by demand, then length")));
cl::opt<unsigned> Delta("lc2k-synthesis-delta", cl::init(0),
                        cl::desc("Allowed extra recipe instructions in register-first mode"));
cl::opt<std::string> Force("lc2k-synthesis-force",
                          cl::desc("Force one verified site=recipe-id within the policy bound"));
cl::opt<bool> Trace("lc2k-synthesis-trace", cl::desc("Log selected LC2K recipes as JSON"));
constexpr StringLiteral Marker("lc2k.recipe.");

constexpr auto rankCosts(Policy P, size_t Length, size_t Demand) {
  return P == RegisterFirst ? std::pair(Demand, Length) : std::pair(Length, Demand);
}
constexpr bool withinAllowance(size_t Length, size_t Shortest, unsigned Allowance) {
  return Length >= Shortest && Length - Shortest <= Allowance;
}

// A 4-instruction recipe that needs 3 registers wins only when register-first
// can look one instruction beyond the shortest 3-instruction, 4-register recipe.
static_assert(rankCosts(CountFirst, 3, 4) < rankCosts(CountFirst, 4, 3));
static_assert(rankCosts(RegisterFirst, 4, 3) < rankCosts(RegisterFirst, 3, 4));
static_assert(!withinAllowance(4, 3, 0) && withinAllowance(4, 3, 1));

[[noreturn]] void fail(const Twine &Message) {
  report_fatal_error(Twine("LC2K synthesis: ") + Message, false);
}

const Recipe &selectRecipe(StringRef Key, StringRef Site, StringRef ForcedID) {
  size_t Shortest = std::numeric_limits<size_t>::max();
  for (const auto &R : lc2kRecipes())
    if (R.Operation == Key)
      Shortest = std::min(Shortest, R.Steps.size());
  if (Shortest == std::numeric_limits<size_t>::max())
    fail(Twine("missing verified rule for ") + Key + " at " + Site);

  const Recipe *Best = nullptr;
  auto Rank = [](const Recipe &R) {
    return std::pair(rankCosts(Mode, R.Steps.size(), R.Demand), R.ID);
  };
  for (const auto &R : lc2kRecipes()) {
    if (R.Operation != Key || (!ForcedID.empty() && R.ID != ForcedID))
      continue;
    if (!withinAllowance(R.Steps.size(), Shortest, Mode == RegisterFirst ? Delta.getValue() : 0))
      continue;
    if (!Best || Rank(R) < Rank(*Best))
      Best = &R;
  }
  if (!Best)
    fail(Twine("forced candidate unknown, wrong operation, or outside the delta bound at ") + Site);
  if (Trace)
    errs() << "LC2K_SELECT " << formatv("{0}", json::Value(json::Object{
        {"site", Site}, {"operation", Key}, {"id", Best->ID},
        {"length", Best->Steps.size()}, {"demand", Best->Demand},
        {"policy", Mode == RegisterFirst ? "register-first" : "count-first"},
        {"delta", Delta.getValue()}, {"live_inputs", "all"},
        {"forced", !ForcedID.empty()}})) << '\n';
  return *Best;
}

// The internal, pure marker carries operands through generic LLVM IR/DAG
// combines. User-provided inline asm is rejected by the subset validator.
// Immediately after SelectionDAG, expand it into ordinary machine SSA.
Value *emit(IRBuilder<> &B, const Recipe &R, ArrayRef<Value *> Inputs) {
  SmallVector<Type *, 2> Types(Inputs.size(), B.getInt32Ty());
  auto *Signature = FunctionType::get(B.getInt32Ty(), Types, false);
  auto *Tag = InlineAsm::get(Signature, (Marker + R.ID).str(),
                            Inputs.size() == 1 ? "=r,r" : "=r,r,r", false);
  return B.CreateCall(Tag, Inputs);
}

void lowerRuntime(Instruction &I, const Recipe &And, StringRef Site) {
  Value *X = I.getOperand(0), *Y = I.getOperand(1);
  auto *Entry = I.getParent();
  auto &Context = I.getContext();
  auto *Function = Entry->getParent();
  auto *Exit = Entry->splitBasicBlock(I.getIterator(), "lc2k.mul.exit." + Site);
  auto *Head = BasicBlock::Create(Context, "lc2k.mul.head." + Site, Function, Exit);
  auto *Add = BasicBlock::Create(Context, "lc2k.mul.add." + Site, Function, Exit);
  auto *Latch = BasicBlock::Create(Context, "lc2k.mul.latch." + Site, Function, Exit);
  Entry->getTerminator()->eraseFromParent();
  IRBuilder<> B(Entry);
  B.CreateBr(Head);

  B.SetInsertPoint(Head);
  auto *Sum = B.CreatePHI(B.getInt32Ty(), 2, "lc2k.sum");
  auto *Addend = B.CreatePHI(B.getInt32Ty(), 2, "lc2k.addend");
  auto *Mask = B.CreatePHI(B.getInt32Ty(), 2, "lc2k.mask");
  Sum->addIncoming(B.getInt32(0), Entry);
  Addend->addIncoming(X, Entry);
  Mask->addIncoming(B.getInt32(1), Entry);
  auto *Bit = emit(B, And, {Y, Mask});
  B.CreateCondBr(B.CreateICmpEQ(Bit, B.getInt32(0)), Latch, Add);

  B.SetInsertPoint(Add);
  auto *Incremented = B.CreateAdd(Sum, Addend);
  B.CreateBr(Latch);

  B.SetInsertPoint(Latch);
  auto *NextSum = B.CreatePHI(B.getInt32Ty(), 2);
  NextSum->addIncoming(Sum, Head);
  NextSum->addIncoming(Incremented, Add);
  auto *NextAddend = B.CreateAdd(Addend, Addend);
  auto *NextMask = B.CreateAdd(Mask, Mask);
  Sum->addIncoming(NextSum, Latch);
  Addend->addIncoming(NextAddend, Latch);
  Mask->addIncoming(NextMask, Latch);
  B.CreateCondBr(B.CreateICmpEQ(NextMask, B.getInt32(0)), Exit, Head);
  I.replaceAllUsesWith(NextSum);
  I.eraseFromParent();
}

class ExpandRecipes : public MachineFunctionPass {
public:
  static char ID;
  ExpandRecipes() : MachineFunctionPass(ID) {}
  StringRef getPassName() const override { return "LC2K expand verified recipes"; }

  bool runOnMachineFunction(MachineFunction &MF) override {
    auto &MRI = MF.getRegInfo();
    const auto &TII = *MF.getSubtarget().getInstrInfo();
    bool Changed = false;
    for (auto &Block : MF)
      for (auto &MI : make_early_inc_range(Block)) {
        if (!MI.isInlineAsm())
          continue;
        StringRef ID(MI.getOperand(InlineAsm::MIOp_AsmString).getSymbolName());
        if (!ID.consume_front(Marker))
          fail("unexpected inline assembly");
        const auto *R = llvm::find_if(lc2kRecipes(), [&](const Recipe &Entry) {
          return Entry.ID == ID;
        });
        if (R == lc2kRecipes().end())
          fail("unrecognized internal recipe marker");

        const unsigned Arity = R->Operation.starts_with("mul:") ? 1 : 2;
        const unsigned First = InlineAsm::MIOp_FirstOperand;
        if (MI.getNumOperands() != First + 2 * (1 + Arity))
          fail("malformed internal recipe operands");
        SmallVector<Register, 12> Values;
        Register Result;
        for (unsigned J = 0; J <= Arity; ++J) {
          unsigned Index = First + 2 * J;
          InlineAsm::Flag Flag(MI.getOperand(Index).getImm());
          const auto &MO = MI.getOperand(Index + 1);
          if (Flag.getNumOperandRegisters() != 1 || !MO.isReg() ||
              (J == 0 ? !Flag.isRegDefKind() : !Flag.isRegUseKind()))
            fail("malformed internal recipe register");
          if (J == 0)
            Result = MO.getReg();
          else
            Values.push_back(MO.getReg());
        }
        Values.push_back(LC2K::R0);
        for (const auto &Step : R->Steps) {
          Register Dest = &Step == &R->Steps.back() ? Result
              : MRI.createVirtualRegister(&LC2K::GPRRegClass);
          BuildMI(Block, MI.getIterator(), MI.getDebugLoc(),
                  TII.get(Step.Opcode == RecipeOpcode::ADD ? LC2K::ADD : LC2K::NOR), Dest)
              .addReg(Values[Step.A]).addReg(Values[Step.B]);
          Values.push_back(Dest);
        }
        MI.eraseFromParent();
        Changed = true;
      }
    return Changed;
  }
};
char ExpandRecipes::ID;
} // namespace

FunctionPass *llvm::createLC2KExpandRecipes() { return new ExpandRecipes(); }

bool llvm::lc2kSynthesisTrace() { return Trace; }

bool llvm::lc2kSynthesisEnabled() { return Mode != Disabled; }

bool llvm::lowerLC2KSynthesis(Module &M) {
  if (!lc2kSynthesisEnabled()) {
    if (!Force.empty() || Delta.getNumOccurrences())
      fail("select a synthesis mode to use recipe options");
    return false;
  }
  auto [ForcedSite, ForcedID] = StringRef(Force).split('=');
  if (!Force.empty() && (ForcedSite.empty() || ForcedID.empty()))
    fail("expected force argument SITE=ID");
  struct Work {
    Instruction *Inst;
    Operation Op;
    std::string Site;
  };
  SmallVector<Work> Pending;
  for (auto &F : M) {
    unsigned Block = 0;
    for (auto &B : F) {
      unsigned Index = 0;
      for (auto &I : B) {
        auto Op = classifyLC2KOperation(I);
        if (Op.Kind == Operation::Eligible || Op.Kind == Operation::Runtime)
          Pending.push_back({&I, std::move(Op), lc2kSite(Block, Index)});
        ++Index;
      }
      ++Block;
    }
  }

  bool Forced = false;
  for (auto &[Inst, Op, Site] : Pending) {
    bool Match = ForcedSite == Site;
    Forced |= Match;
    const Recipe &R = selectRecipe(Op.Kind == Operation::Runtime ? "and" : StringRef(Op.Key),
                                  Site, Match ? ForcedID : StringRef());
    if (Op.Kind == Operation::Runtime) {
      lowerRuntime(*Inst, R, Site);
      continue;
    }
    IRBuilder<> B(Inst);
    Value *A = Inst->getOperand(0), *C = Inst->getOperand(1);
    if (StringRef(Op.Key).starts_with("mul:")) {
      // Discovery uses the right constant first, including two-literal IR.
      Inst->replaceAllUsesWith(emit(B, R, {isa<ConstantInt>(C) ? A : C}));
    } else {
      Inst->replaceAllUsesWith(emit(B, R, {A, C}));
    }
    Inst->eraseFromParent();
  }
  if (!Force.empty() && !Forced)
    fail(Twine("forced site was not found: ") + ForcedSite);
  return !Pending.empty();
}
