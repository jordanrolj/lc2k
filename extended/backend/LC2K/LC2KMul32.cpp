// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// Prescribed mask-and-double CFG; this is not an algorithm discovered by
// search. Exact transition/invariant/32-round evidence is bound by the offline
// export.
#include "LC2KRecipes.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Metadata.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/ErrorHandling.h"
#include "llvm/Support/raw_ostream.h"
using namespace llvm;
namespace llvm::lc2k {
namespace {
CallInst *component(IRBuilder<> &B, Module &M, StringRef Key, Value *A,
                    Value *C, StringRef Site, StringRef Role) {
  Function *F = getGeneratedMarker(M, Key, 2);
  auto *Call = B.CreateCall(F, {A, C}, Site + "." + Role);
  Call->setMetadata(
      "lc2k.structured.mul32",
      MDNode::get(M.getContext(),
                  {MDString::get(M.getContext(), Site),
                   MDString::get(M.getContext(), structuredMulTemplateID()),
                   MDString::get(M.getContext(), Role)}));
  return Call;
}
} // namespace
json::Object structuredCallContext(const Instruction &I) {
  const auto *MD = I.getMetadata("lc2k.structured.mul32");
  if (!MD)
    return json::Object{};
  if (MD->getNumOperands() != 3)
    report_fatal_error("LC2K: malformed internal structured context", false);
  const auto *Site = dyn_cast<MDString>(MD->getOperand(0));
  const auto *Template = dyn_cast<MDString>(MD->getOperand(1));
  const auto *Role = dyn_cast<MDString>(MD->getOperand(2));
  if (!Site || !Template || !Role ||
      Template->getString() != structuredMulTemplateID())
    report_fatal_error("LC2K: malformed internal structured context", false);
  return json::Object{{"site_id", Site->getString()},
                      {"template_id", Template->getString()},
                      {"role", Role->getString()}};
}
void emitStructuredSelectionDiagnostic(const CallBase &Call) {
  auto Context = structuredCallContext(Call);
  auto Site = Context.getString("site_id"), Role = Context.getString("role");
  if (!Site || !Role || *Role != "bit_test")
    return;
  auto O = structuredMulDescription(*Site, "selectiondag-structured-component");
  O["header_ir_block"] = Call.getParent()->getName();
  errs() << "LC2K_STRUCTURED " << json::Value(std::move(O)) << '\n';
}
void expandStructuredMultiply(Instruction &Mul, unsigned SiteIndex) {
  if (!structuredMulAvailable() || Mul.getOpcode() != Instruction::Mul ||
      !Mul.getType()->isIntegerTy(32) || Mul.hasNoUnsignedWrap() ||
      Mul.hasNoSignedWrap())
    report_fatal_error("LC2K: invalid structured multiplication request",
                       false);
  Module &M = *Mul.getModule();
  Function &F = *Mul.getFunction();
  LLVMContext &C = M.getContext();
  Value *X = Mul.getOperand(0), *Y = Mul.getOperand(1);
  std::string Site = "mul32." + std::to_string(SiteIndex);
  BasicBlock *Before = Mul.getParent();
  BasicBlock *After =
      Before->splitBasicBlock(&Mul, "lc2k." + Site + ".continuation");
  Before->getTerminator()->eraseFromParent();
  auto *Header = BasicBlock::Create(C, "lc2k." + Site + ".header", &F, After);
  auto *Add = BasicBlock::Create(C, "lc2k." + Site + ".add", &F, After);
  auto *Step = BasicBlock::Create(C, "lc2k." + Site + ".step", &F, After);
  IRBuilder<> Pre(Before);
  Pre.CreateBr(Header);
  auto *I32 = Type::getInt32Ty(C);
  IRBuilder<> H(Header);
  auto *Acc = H.CreatePHI(I32, 2, Site + ".acc");
  auto *Term = H.CreatePHI(I32, 2, Site + ".term");
  auto *Mask = H.CreatePHI(I32, 2, Site + ".mask");
  Acc->addIncoming(ConstantInt::get(I32, 0), Before);
  Term->addIncoming(X, Before);
  Mask->addIncoming(ConstantInt::get(I32, 1), Before);
  auto *Bit = component(H, M, "and", Y, Mask, Site, "bit_test");
  H.CreateCondBr(H.CreateICmpNE(Bit, ConstantInt::get(I32, 0)), Add, Step);
  IRBuilder<> A(Add);
  auto *Sum = component(A, M, "native:add", Acc, Term, Site, "accumulate");
  A.CreateBr(Step);
  IRBuilder<> S(Step);
  auto *NextAcc = S.CreatePHI(I32, 2, Site + ".next_acc");
  NextAcc->addIncoming(Acc, Header);
  NextAcc->addIncoming(Sum, Add);
  auto *NextTerm =
      component(S, M, "native:add", Term, Term, Site, "term_double");
  auto *NextMask =
      component(S, M, "native:add", Mask, Mask, Site, "mask_double");
  Acc->addIncoming(NextAcc, Step);
  Term->addIncoming(NextTerm, Step);
  Mask->addIncoming(NextMask, Step);
  S.CreateCondBr(S.CreateICmpNE(NextMask, ConstantInt::get(I32, 0)), Header,
                 After);
  Mul.replaceAllUsesWith(NextAcc);
  Mul.eraseFromParent();
  auto O = structuredMulDescription(Site, "target-ir-structured-expansion");
  O["header_ir_block"] = Header->getName();
  errs() << "LC2K_STRUCTURED_PREPARE " << json::Value(std::move(O)) << '\n';
}
} // namespace llvm::lc2k
