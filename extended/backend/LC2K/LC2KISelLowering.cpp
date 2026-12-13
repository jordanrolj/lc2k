// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "LC2K.h"
#include "LC2KRecipes.h"
#include "llvm/IR/Instructions.h"
#include "llvm/CodeGen/MachineFunction.h"
#include "llvm/CodeGen/MachineRegisterInfo.h"
#include "llvm/CodeGen/SelectionDAG.h"
using namespace llvm;
LC2KTargetLowering::LC2KTargetLowering(const TargetMachine &TM, const TargetRegisterInfo *RI) : TargetLowering(TM) {
  addRegisterClass(MVT::i32, &LC2K::GPRRegClass);
  setStackPointerRegisterToSaveRestore(LC2K::R5);
  setBooleanContents(ZeroOrOneBooleanContent);
  setOperationAction(ISD::BR_CC, MVT::i32, Custom);
  setOperationAction(ISD::BRCOND, MVT::Other, Expand);
  setOperationAction(ISD::SETCC, MVT::i32, Expand);
  setOperationAction(ISD::SELECT, MVT::i32, Expand);
  setOperationAction(ISD::SELECT_CC, MVT::i32, Expand);
  setOperationAction(ISD::GlobalAddress, MVT::i32, Custom);
  setOperationAction(ISD::SIGN_EXTEND_INREG, MVT::i1, Expand);
  computeRegisterProperties(RI);
}
SDValue LC2KTargetLowering::LowerFormalArguments(SDValue Chain,
    CallingConv::ID CC, bool VarArg, const SmallVectorImpl<ISD::InputArg> &Ins,
    const SDLoc &DL, SelectionDAG &DAG, SmallVectorImpl<SDValue> &Vals) const {
  if (CC != CallingConv::C || VarArg || Ins.size() > 3)
    report_fatal_error("LC2K: expected leaf C convention, at most three i32 arguments");
  const MCPhysReg Args[] = {LC2K::R1, LC2K::R2, LC2K::R3};
  auto &MRI = DAG.getMachineFunction().getRegInfo();
  for (unsigned I = 0; I < Ins.size(); ++I) {
    if (Ins[I].VT != MVT::i32) report_fatal_error("LC2K: argument must be i32");
    Register V = MRI.createVirtualRegister(&LC2K::GPRRegClass);
    MRI.addLiveIn(Args[I], V);
    Vals.push_back(DAG.getCopyFromReg(Chain, DL, V, MVT::i32));
  }
  return Chain;
}
SDValue LC2KTargetLowering::LowerReturn(SDValue Chain, CallingConv::ID,
    bool, const SmallVectorImpl<ISD::OutputArg> &Outs,
    const SmallVectorImpl<SDValue> &Vals, const SDLoc &DL, SelectionDAG &DAG) const {
  if (Outs.size() != 1 || Outs[0].VT != MVT::i32)
    report_fatal_error("LC2K: return must be one i32");
  Chain = DAG.getCopyToReg(Chain, DL, LC2K::R1, Vals[0], SDValue());
  return DAG.getNode(LC2KISD::RET, DL, MVT::Other, Chain,
      DAG.getRegister(LC2K::R1, MVT::i32), Chain.getValue(1));
}
SDValue LC2KTargetLowering::LowerOperation(SDValue Op, SelectionDAG &DAG) const {
  SDLoc DL(Op);
  if (Op.getOpcode() == ISD::GlobalAddress) {
    auto *G = cast<GlobalAddressSDNode>(Op);
    // Preserve bytes until a recognized LOAD/STORE consumes this wrapper.
    return DAG.getNode(LC2KISD::ADDR, DL, MVT::i32,
        DAG.getTargetGlobalAddress(G->getGlobal(), DL, MVT::i32, G->getOffset()));
  }
  if (Op.getOpcode() == ISD::BR_CC) {
    auto CC = cast<CondCodeSDNode>(Op.getOperand(1))->get();
    if (CC != ISD::SETEQ && CC != ISD::SETNE)
      report_fatal_error("LC2K: only equality/inequality branches are supported");
    return DAG.getNode(LC2KISD::BR_CC, DL, MVT::Other, Op.getOperand(0),
        Op.getOperand(2), Op.getOperand(3),
        DAG.getTargetConstant(CC == ISD::SETNE, DL, MVT::i32), Op.getOperand(4));
  }
  report_fatal_error("LC2K: unsupported custom lowering");
}
const char *LC2KTargetLowering::getTargetNodeName(unsigned O) const {
  switch (O) {
  case LC2KISD::RET: return "LC2KISD::RET";
  case LC2KISD::BR_CC: return "LC2KISD::BR_CC";
  case LC2KISD::ADDR: return "LC2KISD::ADDR";
  default: return nullptr;
  }
}

// Internal calls preserve raw observed arithmetic before SelectionDAG combines.
// They never become ABI calls: no CALL/JALR, clobbers, fixed temporaries or
// stack arguments are emitted. Each exported SSA step is a real ADD/NOR machine
// node, and SelectionDAG's scheduler creates virtual registers before
// allocation.
SDValue LC2KTargetLowering::LowerCall(CallLoweringInfo &CLI,
                                      SmallVectorImpl<SDValue> &InVals) const {
  const Function *F = CLI.CB ? CLI.CB->getCalledFunction() : nullptr;
  std::string Key = F ? lc2k::operationKeyFromMarker(*F) : "";
  if (!lc2k::synthesisEnabled() || Key.empty())
    report_fatal_error(
        "LC2K: user calls and helper-library fallbacks are unsupported", false);
  if (Key == "native:add") {
    if (!F || !CLI.CB || !lc2k::structuredMulAvailable() ||
        lc2k::structuredCallContext(*CLI.CB).empty() ||
        CLI.OutVals.size() != 2 || CLI.Ins.size() != 1)
      report_fatal_error("LC2K: native structured ADD marker contract mismatch",
                         false);
    InVals.push_back(
        SDValue(CLI.DAG.getMachineNode(LC2K::ADD, CLI.DL, MVT::i32,
                                       CLI.OutVals[0], CLI.OutVals[1]),
                0));
    CLI.IsTailCall = false;
    return CLI.Chain;
  }
  const bool StructuredAnd =
      Key == "and" && CLI.CB && !lc2k::structuredCallContext(*CLI.CB).empty();
  const lc2k::Recipe *R = StructuredAnd ? lc2k::structuredMulAndRecipe()
                                      : lc2k::lookupRecipe(Key);
  if (!R || CLI.OutVals.size() != R->Arity || CLI.Ins.size() != 1 ||
      CLI.Ins[0].VT != MVT::i32 || CLI.IsVarArg)
    report_fatal_error("LC2K: generated marker/rule contract mismatch", false);
  SmallVector<SDValue, 16> Values;
  Values.push_back(CLI.DAG.getRegister(LC2K::R0, MVT::i32));
  for (SDValue V : CLI.OutVals) {
    if (V.getValueType() != MVT::i32)
      report_fatal_error("LC2K: generated inputs must be i32", false);
    Values.push_back(V);
  }
  for (unsigned I = 0; I < R->Count; ++I) {
    const auto &S = R->Instructions[I];
    Values.push_back(SDValue(
        CLI.DAG.getMachineNode(S.Opcode == 0 ? LC2K::ADD : LC2K::NOR, CLI.DL,
                               MVT::i32, Values[S.A], Values[S.B]),
        0));
  }
  InVals.push_back(Values[R->Output]);
  CLI.IsTailCall = false;
  lc2k::emitSelectionDiagnostic(*R, StructuredAnd);
  if (CLI.CB)
    lc2k::emitStructuredSelectionDiagnostic(*CLI.CB);
  return CLI.Chain;
}
