// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// One nonfatal admission checker supplies discovery and the fatal compile gate.
// APIs and source-envelope facts are pinned to llvmorg-20.1.8.
#include "LC2KValidate.h"
#include "LC2KRecipes.h"
#include "llvm/ADT/SmallVector.h"
#include "llvm/IR/ConstantRange.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/DataLayout.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Metadata.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/Support/ErrorHandling.h"
using namespace llvm;
namespace {
bool wordObject(const Type *T) {
  if (T->isIntegerTy(32))
    return true;
  const auto *A = dyn_cast<ArrayType>(T);
  return A && A->getNumElements() && A->getNumElements() <= 65536 &&
         A->getElementType()->isIntegerTy(32);
}
bool isNot(const Value *V) {
  const auto *B = dyn_cast<BinaryOperator>(V);
  const auto *C = B && B->getOpcode() == Instruction::Xor
                      ? dyn_cast<ConstantInt>(B->getOperand(1))
                      : nullptr;
  return C && C->isMinusOne();
}
std::string attributesIssue(const Function &F, bool Adapter) {
  for (unsigned I = 0; I < F.arg_size(); ++I) {
    for (Attribute A : F.getAttributes().getParamAttrs(I)) {
      if (A.isEnumAttribute() && A.getKindAsEnum() == Attribute::NoUndef)
        continue;
      if (A.isEnumAttribute() && A.getKindAsEnum() == Attribute::Returned) {
        // Pinned Clang annotates identity arguments with this semantic fact.
        // Check it directly instead of accepting arbitrary foreign ABI attrs.
        for (const BasicBlock &B : F)
          if (const auto *R = dyn_cast<ReturnInst>(B.getTerminator()))
            if (R->getReturnValue() != F.getArg(I))
              return "returned parameter must be returned directly on every "
                     "exit";
        continue;
      }
      return "unsupported parameter attribute";
    }
  }
  for (Attribute A : F.getAttributes().getRetAttrs())
    if (!A.isEnumAttribute() || A.getKindAsEnum() != Attribute::NoUndef)
      return "unsupported result attribute";
  for (Attribute A : F.getAttributes().getFnAttrs()) {
    if (A.isStringAttribute()) {
      StringRef K = A.getKindAsString(), V = A.getValueAsString();
      if (Adapter && K == "target-cpu" && V == "generic-rv32")
        continue;
      if (Adapter && K == "target-features") {
        SmallVector<StringRef, 128> Features;
        V.split(Features, ',');
        for (StringRef Feature : Features)
          if (Feature.empty() || (Feature.front() != '-' &&
                                  Feature != "+32bit" && Feature != "+relax"))
            return "adapter requires RV32I without extra enabled extensions";
        continue;
      }
      if ((K == "no-builtins" && V.empty()) ||
          (K == "no-trapping-math" && V == "true") ||
          (K == "stack-protector-buffer-size" && V == "8") ||
          (K == "frame-pointer" && (V == "all" || V == "none")))
        continue;
      return (Twine("unsupported function attribute ") + K).str();
    }
    switch (A.getKindAsEnum()) {
    case Attribute::MustProgress:
    case Attribute::NoFree:
    case Attribute::NoRecurse:
    case Attribute::NoSync:
    case Attribute::NoUnwind:
    case Attribute::WillReturn:
    case Attribute::Memory:
    case Attribute::NoCallback:
      break;
    default:
      return "unsupported function attribute";
    }
  }
  return "";
}

struct Admission {
  std::string Reason;
  bool fail(const Twine &Message) {
    Reason = Message.str();
    return false;
  }
  bool initializer(const Constant *C) {
    if (const auto *I = dyn_cast<ConstantInt>(C))
      return I->getType()->isIntegerTy(32) ||
             fail("global initializer must consist of i32 words");
    if ((isa<ConstantAggregateZero>(C) || isa<ConstantDataSequential>(C)) &&
        wordObject(C->getType()))
      return true;
    if (const auto *A = dyn_cast<ConstantArray>(C)) {
      if (!wordObject(A->getType()))
        return fail("only one-dimensional i32 arrays are admitted");
      for (const Use &U : A->operands())
        if (!initializer(cast<Constant>(U.get())))
          return false;
      return true;
    }
    return fail("global initializer is not a defined integer/array");
  }
  const GlobalVariable *pointer(const Value *P) {
    auto bad = [&](const Twine &Message) -> const GlobalVariable * {
      fail(Message);
      return nullptr;
    };
    if (!P->getType()->isPointerTy() || P->getType()->getPointerAddressSpace())
      return bad("only address-space-zero global i32 addresses are admitted");
    if (const auto *G = dyn_cast<GlobalVariable>(P))
      return G;
    const auto *G = dyn_cast<GEPOperator>(P);
    if (!G || !isa<GlobalVariable>(G->getPointerOperand()))
      return bad(
          "address must be a global or a direct constant-index global GEP");
    if (G->getInRange() ||
        ((G->hasNoUnsignedWrap() || G->hasNoUnsignedSignedWrap()) &&
         !G->isInBounds()))
      return bad("GEP range/nowrap flags outside the admitted inbounds form");
    const auto *Base = cast<GlobalVariable>(G->getPointerOperand());
    SmallVector<const ConstantInt *, 2> Indices;
    for (const Use &U : G->indices()) {
      const auto *C = dyn_cast<ConstantInt>(U.get());
      if (!C || C->isNegative() || C->getValue().getActiveBits() > 31)
        return bad("GEP requires nonnegative constant indices");
      Indices.push_back(C);
    }
    if (G->getSourceElementType()->isIntegerTy(8)) {
      if (Indices.size() != 1)
        return bad("byte GEP requires one constant offset");
      // Check the object before asking DataLayout about an arbitrary type.
      if (!wordObject(Base->getValueType()))
        return bad("byte GEP base is not an admitted i32 object");
      uint64_t Bytes = Indices[0]->getZExtValue();
      uint64_t Size = Base->getParent()
                          ->getDataLayout()
                          .getTypeAllocSize(Base->getValueType())
                          .getFixedValue();
      if (Bytes % 4 || Bytes + 4 > Size)
        return bad(
            "byte GEP offset must identify one aligned in-range i32 word");
      return Base;
    }
    if (G->getSourceElementType() != Base->getValueType())
      return bad("GEP source type must match its global object");
    if (Indices.empty() || !Indices[0]->isZero())
      return bad("GEP must stay within its global object (first index zero)");
    if (Base->getValueType()->isIntegerTy(32)) {
      if (Indices.size() != 1)
        return bad("invalid scalar global GEP");
      return Base;
    }
    const auto *A = dyn_cast<ArrayType>(Base->getValueType());
    if (!A || !wordObject(A) || Indices.size() != 2 ||
        Indices[1]->getZExtValue() >= A->getNumElements())
      return bad("array GEP index outside the declared object");
    return Base;
  }
  bool value(const Value *V) {
    if (isa<UndefValue>(V) || isa<PoisonValue>(V))
      return fail("undef and poison values are not admitted");
    if (V->getType()->isPointerTy())
      return pointer(V) != nullptr;
    if (isa<BasicBlock>(V))
      return true;
    if (!V->getType()->isIntegerTy(32) && !V->getType()->isIntegerTy(1))
      return fail("only i32 data and i1 branch conditions are admitted");
    if (isa<Constant>(V) && !isa<ConstantInt>(V))
      return fail("only literal integer data operands are admitted");
    return true;
  }
  bool instruction(const Instruction &I, bool AllowGenerated) {
    SmallVector<std::pair<unsigned, MDNode *>, 4> MDs;
    I.getAllMetadata(MDs);
    for (const auto &MD : MDs)
      if (MD.first != LLVMContext::MD_tbaa)
        return fail("only frontend TBAA instruction metadata is admitted");
    if (const auto *O = dyn_cast<OverflowingBinaryOperator>(&I))
      if (O->hasNoSignedWrap() || O->hasNoUnsignedWrap())
        return fail(
            "overflow flags are outside the modular arithmetic contract");
    if (const auto *D = dyn_cast<PossiblyDisjointInst>(&I))
      if (D->isDisjoint())
        return fail("disjoint flag is outside the modular arithmetic contract");
    if (const auto *E = dyn_cast<PossiblyExactOperator>(&I))
      if (E->isExact())
        return fail("exact flags are outside the modular arithmetic contract");
    if (!I.getType()->isVoidTy() && !I.getType()->isIntegerTy(32) &&
        !I.getType()->isIntegerTy(1) && !I.getType()->isPointerTy())
      return fail(
          "instruction result must be i32, i1, or an admitted global address");
    for (const Use &U : I.operands())
      if ((!isa<GetElementPtrInst>(I) || !isa<ConstantInt>(U.get())) &&
          !value(U.get()))
        return false;
    switch (I.getOpcode()) {
    case Instruction::Add:
      return I.getType()->isIntegerTy(32) || fail("ADD must operate on i32");
    case Instruction::Xor:
      return (I.getType()->isIntegerTy(32) && isNot(&I)) ||
             fail("only xor i32 x, -1 (NOT) is admitted");
    case Instruction::And:
    case Instruction::Mul:
      return (AllowGenerated && !lc2k::eligibleOperationKey(I).empty()) ||
             fail(Twine("instruction '") + I.getOpcodeName() +
                  "' requires a modeled operation and -lc2k-synth");
    case Instruction::Or: {
      if (AllowGenerated && !lc2k::eligibleOperationKey(I).empty())
        return true;
      const auto *U =
          I.hasOneUse() ? dyn_cast<Instruction>(*I.user_begin()) : nullptr;
      return (I.getType()->isIntegerTy(32) && U && isNot(U)) ||
             fail("OR is admitted only immediately under NOT as raw NOR");
    }
    case Instruction::ICmp: {
      const auto &C = cast<ICmpInst>(I);
      if (C.hasSameSign())
        return fail("samesign flag is outside the modular arithmetic contract");
      if (!C.getOperand(0)->getType()->isIntegerTy(32) || !C.isEquality())
        return fail("only i32 equality/inequality comparisons are admitted");
      for (const User *U : C.users())
        if (!isa<BranchInst>(U))
          return fail("i1 comparison results may only control branches");
      return true;
    }
    case Instruction::Br: {
      const auto &B = cast<BranchInst>(I);
      return (!B.isConditional() || isa<ICmpInst>(B.getCondition()) ||
              isa<ConstantInt>(B.getCondition())) ||
             fail("conditional branch requires an equality comparison");
    }
    case Instruction::PHI:
      return I.getType()->isIntegerTy(32) || fail("only i32 PHIs are admitted");
    case Instruction::Ret:
      return true;
    case Instruction::GetElementPtr:
      if (!pointer(&I))
        return false;
      for (const User *U : I.users())
        if (!isa<LoadInst>(U) && !isa<StoreInst>(U))
          return fail("global GEPs may only be used by loads/stores");
      return true;
    case Instruction::Load: {
      const auto &L = cast<LoadInst>(I);
      if (!L.getType()->isIntegerTy(32) || L.isAtomic() || L.isVolatile() ||
          L.getAlign() != Align(4))
        return fail(
            "load must be nonvolatile, nonatomic, four-byte-aligned i32");
      return pointer(L.getPointerOperand()) != nullptr;
    }
    case Instruction::Store: {
      const auto &S = cast<StoreInst>(I);
      if (!S.getValueOperand()->getType()->isIntegerTy(32) || S.isAtomic() ||
          S.isVolatile() || S.getAlign() != Align(4))
        return fail(
            "store must be nonvolatile, nonatomic, four-byte-aligned i32");
      const auto *Base = pointer(S.getPointerOperand());
      return Base &&
             (!Base->isConstant() || fail("store to a constant global object"));
    }
    default:
      return fail(Twine("instruction '") + I.getOpcodeName() + "'");
    }
  }
  bool metadata(const Module &M, bool Adapter) {
    for (const NamedMDNode &N : M.named_metadata())
      if (N.getName() != "llvm.ident" && N.getName() != "llvm.module.flags")
        return fail(Twine("unsupported module metadata ") + N.getName());
    if (const NamedMDNode *Flags = M.getModuleFlagsMetadata()) {
      if (!Adapter && Flags->getNumOperands())
        return fail(
            "direct LC2K IR must not carry foreign target module flags");
      for (const MDNode *N : Flags->operands()) {
        if (N->getNumOperands() != 3)
          return fail("malformed module flag");
        const auto *Name = dyn_cast<MDString>(N->getOperand(1));
        if (!Name)
          return fail("malformed module flag name");
        StringRef K = Name->getString();
        if (K == "target-abi") {
          const auto *S = dyn_cast<MDString>(N->getOperand(2));
          if (!S || S->getString() != "ilp32")
            return fail("adapter requires ilp32 ABI");
        } else if (K == "wchar_size" || K == "SmallDataLimit") {
          const auto *V = mdconst::dyn_extract<ConstantInt>(N->getOperand(2));
          if (!V || V->getZExtValue() != (K == "wchar_size" ? 4 : 0))
            return fail("unexpected frontend module flag value");
        } else if (K == "riscv-isa") {
          const auto *ISA = dyn_cast<MDNode>(N->getOperand(2));
          const auto *S = ISA && ISA->getNumOperands() == 1
                              ? dyn_cast<MDString>(ISA->getOperand(0))
                              : nullptr;
          if (!S || S->getString() != "rv32i2p1")
            return fail("adapter requires rv32i2p1 frontend ISA");
        } else
          return fail(Twine("unsupported frontend module flag ") + K);
      }
    }
    if (Adapter) {
      const auto *ID = M.getNamedMetadata("llvm.ident");
      if (!ID || ID->getNumOperands() != 1 ||
          ID->getOperand(0)->getNumOperands() != 1)
        return fail(
            "adapter requires pinned Clang 20.1.8 producer identification");
      const auto *S = dyn_cast<MDString>(ID->getOperand(0)->getOperand(0));
      StringRef Producer = S ? S->getString() : StringRef();
      if (!Producer.consume_front("clang version 20.1.8") ||
          (!Producer.empty() && !Producer.starts_with(" ")))
        return fail("adapter requires pinned Clang 20.1.8");
    }
    return true;
  }
  bool module(const Module &M, bool Adapter, bool AllowGenerated) {
    if (M.getTargetTriple() !=
        (Adapter ? "riscv32-unknown-unknown-elf" : LC2KTriple))
      return fail(
          "target triple does not match the explicitly selected input route");
    if (M.getDataLayoutStr() !=
        (Adapter ? "e-m:e-p:32:32-i64:64-n32-S128" : LC2KDataLayout))
      return fail(
          "data layout does not match the explicitly selected input route");
    if (!M.getModuleInlineAsm().empty() || !M.alias_empty() || !M.ifunc_empty())
      return fail(
          "inline assembly, aliases, and indirect functions are not admitted");
    if (!metadata(M, Adapter))
      return false;
    for (const GlobalVariable &G : M.globals()) {
      if (!wordObject(G.getValueType()) || G.getAddressSpace() ||
          G.isThreadLocal() || !G.hasInitializer() || G.hasSection() ||
          G.hasComdat() || G.isExternallyInitialized() ||
          (!G.hasExternalLinkage() && !G.hasLocalLinkage() &&
           !G.hasCommonLinkage()))
        return fail(
            "global must be an initialized i32 or one-dimensional i32 array");
      if (G.getAlign().value_or(
              M.getDataLayout().getABITypeAlign(G.getValueType())) != Align(4))
        return fail("global alignment must be four bytes");
      if (!initializer(G.getInitializer()))
        return false;
    }
    if (M.size() != 1)
      return fail(
          "module must contain exactly one defined leaf function 'kernel'");
    const Function &F = *M.begin();
    if (F.getName() != "kernel" || F.isDeclaration() || F.isVarArg() ||
        F.getCallingConv() != CallingConv::C || F.arg_size() > 3 ||
        !F.getReturnType()->isIntegerTy(32) || F.hasPersonalityFn() ||
        F.hasSection() || F.hasComdat() || !F.hasExternalLinkage() ||
        F.hasGC() || F.hasPrefixData() || F.hasPrologueData())
      return fail(
          "expected one nonvariadic C-convention i32 kernel with <=3 inputs");
    for (const Argument &A : F.args())
      if (!A.getType()->isIntegerTy(32))
        return fail("kernel arguments must be i32");
    Reason = attributesIssue(F, Adapter);
    if (!Reason.empty())
      return false;
    for (const BasicBlock &B : F)
      for (const Instruction &I : B)
        if (!instruction(I, AllowGenerated && !Adapter))
          return false;
    return true;
  }
};
} // namespace
std::string llvm::lc2kFunctionAttributeIssue(const Function &F, bool Adapter) {
  return attributesIssue(F, Adapter);
}
std::string llvm::lc2kInstructionIssue(const Instruction &I,
                                       bool AllowGenerated) {
  Admission A;
  A.instruction(I, AllowGenerated);
  return A.Reason;
}
std::string llvm::lc2kModuleAdmissionIssue(const Module &M, bool Adapter,
                                           bool AllowGenerated) {
  Admission A;
  A.module(M, Adapter, AllowGenerated);
  return A.Reason;
}
void llvm::validateLC2KModule(const Module &M, bool Adapter) {
  std::string Why = lc2kModuleAdmissionIssue(
      M, Adapter, lc2k::synthesisEnabled() && !Adapter);
  if (!Why.empty())
    report_fatal_error(Twine("LC2K unsupported IR: ") + Why, false);
}
