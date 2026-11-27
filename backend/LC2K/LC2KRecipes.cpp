// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "LC2KRecipes.h"
#include "llvm/ADT/STLExtras.h"
#include "llvm/ADT/SmallString.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/Support/FormatVariadic.h"
#include "llvm/Support/JSON.h"
#include <array>

using namespace llvm;
namespace {
#include "LC2KRecipePool.inc"

json::Array flags(const Instruction &I) {
  json::Array Result;
  if (const auto *O = dyn_cast<OverflowingBinaryOperator>(&I)) {
    if (O->hasNoSignedWrap())
      Result.push_back("nsw");
    if (O->hasNoUnsignedWrap())
      Result.push_back("nuw");
  }
  if (const auto *O = dyn_cast<PossiblyDisjointInst>(&I))
    if (O->isDisjoint())
      Result.push_back("disjoint");
  if (const auto *O = dyn_cast<PossiblyExactOperator>(&I))
    if (O->isExact())
      Result.push_back("exact");
  if (const auto *C = dyn_cast<ICmpInst>(&I))
    if (C->hasSameSign())
      Result.push_back("samesign");
  return Result;
}

bool rawNot(const Instruction &I) {
  if (I.getOpcode() != Instruction::Xor || !I.getType()->isIntegerTy(32))
    return false;
  const auto *C = dyn_cast<ConstantInt>(I.getOperand(1));
  return C && C->isMinusOne();
}
} // namespace

ArrayRef<Recipe> llvm::lc2kRecipes() { return RecipePool; }

std::string llvm::lc2kSite(unsigned Block, unsigned Index) {
  return "b" + std::to_string(Block) + "i" + std::to_string(Index);
}

Operation llvm::classifyLC2KOperation(const Instruction &I) {
  std::string Key(I.getOpcodeName());
  Operation Unsupported{Operation::Unsupported, Key, "unsupported"};
  Operation Native{Operation::Native, Key, "native"};
  if (!flags(I).empty())
    return Unsupported;

  switch (I.getOpcode()) {
  case Instruction::Or:
    if (I.hasOneUse())
      if (const auto *U = dyn_cast<Instruction>(*I.user_begin()))
        if (rawNot(*U) && U->getOperand(0) == &I)
          return {Operation::Native, "nor", "native"};
    [[fallthrough]];
  case Instruction::And:
  case Instruction::Mul:
    if (!I.getType()->isIntegerTy(32))
      return Unsupported;
    for (const Value *V : I.operand_values())
      if (isa<UndefValue>(V))
        return Unsupported;
    if (I.getOpcode() == Instruction::Mul) {
      const auto *C = dyn_cast<ConstantInt>(I.getOperand(1));
      if (!C)
        C = dyn_cast<ConstantInt>(I.getOperand(0));
      if (!C)
        return {Operation::Runtime, "mul:runtime", "synthesis-eligible"};
      Key += ":" + std::to_string(C->getZExtValue());
    }
    return {Operation::Eligible, Key, "synthesis-eligible"};
  case Instruction::Xor:
    if (rawNot(I))
      return {Operation::Native, "not", "native"};
    return Unsupported;
  case Instruction::Add:
  case Instruction::PHI:
    return I.getType()->isIntegerTy(32) ? Native : Unsupported;
  case Instruction::Load: {
    const auto &L = cast<LoadInst>(I);
    return L.getType()->isIntegerTy(32) && !L.isAtomic() && !L.isVolatile() &&
                   L.getAlign() == Align(4)
               ? Native : Unsupported;
  }
  case Instruction::ICmp: {
    const auto &C = cast<ICmpInst>(I);
    return C.isEquality() && C.getOperand(0)->getType()->isIntegerTy(32)
               ? Native : Unsupported;
  }
  case Instruction::Store: {
    const auto &S = cast<StoreInst>(I);
    return S.getValueOperand()->getType()->isIntegerTy(32) && !S.isAtomic() &&
                   !S.isVolatile() && S.getAlign() == Align(4)
               ? Native : Unsupported;
  }
  case Instruction::Ret:
  case Instruction::Br:
  case Instruction::GetElementPtr:
    return Native;
  default:
    return Unsupported;
  }
}

void llvm::discoverLC2KOperations(const Module &M, raw_ostream &OS) {
  json::Array Rows;
  for (const auto &F : M) {
    unsigned Block = 0;
    for (const auto &B : F) {
      unsigned Index = 0;
      for (const auto &I : B) {
        const auto Op = classifyLC2KOperation(I);
        json::Array Constants;
        for (unsigned J = 0; J < I.getNumOperands(); ++J)
          if (const auto *C = dyn_cast<ConstantInt>(I.getOperand(J))) {
            SmallString<40> Bits;
            C->getValue().toStringUnsigned(Bits);
            Constants.push_back(json::Object{{"position", J}, {"value", Bits.str().str()}});
          }
        std::string Type;
        raw_string_ostream TypeStream(Type);
        I.getType()->print(TypeStream);
        StringRef Required = Op.Kind == Operation::Runtime ? "and" : StringRef(Op.Key);
        bool NeedsRule = Op.Kind == Operation::Eligible || Op.Kind == Operation::Runtime;
        bool Missing = NeedsRule && !llvm::any_of(lc2kRecipes(), [&](const Recipe &R) {
          return R.Operation == Required;
        });
        Rows.push_back(json::Object{
            {"function", F.getName()}, {"block", B.getName()}, {"site", lc2kSite(Block, Index++)},
            {"opcode", I.getOpcodeName()}, {"operation", Op.Key}, {"type", Type},
            {"flags", flags(I)}, {"constants", std::move(Constants)},
            {"classification", Op.Classification}, {"search_request", Missing},
            {"recipe_key", NeedsRule ? Required.str() : std::string()}});
      }
      ++Block;
    }
  }
  OS << formatv("{0:2}\n", json::Value(std::move(Rows)));
}
