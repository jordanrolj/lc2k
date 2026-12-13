// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// Offline generated rules enter the normal LLVM pipeline at one declared
// boundary. No target sequences, search, or solver live in this compiler file.
#include "LC2KRecipes.h"
#include "LC2KGeneratedConfig.h"
#include "LC2KValidate.h"
#include "llvm/ADT/SmallVector.h"
#include "llvm/IR/ConstantRange.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/Pass.h"
#include "llvm/Support/CommandLine.h"
#include "llvm/Support/ErrorHandling.h"
#include "llvm/Support/raw_ostream.h"
#include <algorithm>
#include <array>
#include <map>
#include <set>
#include <tuple>

using namespace llvm;
static cl::opt<bool> EnableSynthesis(
    "lc2k-synth", cl::init(false),
    cl::desc(
        "Use offline verified generated LC2K rules for eligible arithmetic"));
enum class RecipePolicy { Count, Registers };
static cl::opt<RecipePolicy> SynthesisPolicy(
    "lc2k-synth-policy", cl::desc("Rank the shared verified LC2K pool"),
    cl::values(clEnumValN(RecipePolicy::Count, "synth-count", "Instruction count first"),
               clEnumValN(RecipePolicy::Registers, "synth-regs", "Register demand first")),
    cl::init(RecipePolicy::Count));
static cl::opt<unsigned> ExtraInstructions(
    "lc2k-extra-instructions", cl::init(1),
    cl::desc("Extra instructions allowed above the shortest verified recipe in synth-regs"));
static cl::opt<std::string> SweepKey(
    "lc2k-sweep-key", cl::init(""),
    cl::desc("Operation key for an offline verified candidate sweep"));
static cl::opt<std::string> SweepCandidateID(
    "lc2k-sweep-candidate-id", cl::init(""),
    cl::desc("Verified candidate ID to use for the sweep operation"));

namespace llvm::lc2k {
#if LC2K_GENERATED_RULES_VALID
#include "LC2KRecipes.inc"
#else
static constexpr std::array<Recipe, 0> GeneratedRecipes = {};
static constexpr char GeneratedPoolHash[] = "";
static constexpr char StructuredMulTemplateID[] = "";
static constexpr char StructuredMulTemplateHash[] = "";
static constexpr char StructuredMulAndCandidateID[] = "";
static constexpr char StructuredMulProofHash[] = "";
static constexpr unsigned StructuredMulRounds = 0;
#endif

bool synthesisEnabled() {
  if (SweepKey.getValue().empty() != SweepCandidateID.getValue().empty() ||
      (!SweepKey.getValue().empty() && !EnableSynthesis))
    report_fatal_error("LC2K candidate sweep requires -lc2k-synth, "
                       "-lc2k-sweep-key and -lc2k-sweep-candidate-id", false);
  return EnableSynthesis;
}
bool generatedPoolValid() {
  return LC2K_GENERATED_RULES_VALID &&
         StringRef(GeneratedPoolHash) == LC2K_GENERATED_POOL_HASH_EXPECTED;
}
StringRef generatedPoolReason() {
  if (LC2K_GENERATED_RULES_VALID && !generatedPoolValid())
    return "compiled table/manifest pool hash mismatch";
  return LC2K_GENERATED_RULES_REASON;
}
StringRef generatedPoolHash() { return GeneratedPoolHash; }
StringRef markerPrefix() { return "__lc2k_generated_"; }

static bool isNot(const Instruction &I) {
  auto *B = dyn_cast<BinaryOperator>(&I);
  auto *C = B && B->getOpcode() == Instruction::Xor
                ? dyn_cast<ConstantInt>(B->getOperand(1))
                : nullptr;
  return C && C->isMinusOne() && B->getType()->isIntegerTy(32);
}
static bool nativeNorInput(const Instruction &I) {
  if (I.getOpcode() != Instruction::Or || !I.hasOneUse())
    return false;
  auto *User = dyn_cast<Instruction>(*I.user_begin());
  return User && isNot(*User);
}
static std::string flagsReason(const Instruction &I) {
  if (const auto *O = dyn_cast<OverflowingBinaryOperator>(&I))
    if (O->hasNoSignedWrap() || O->hasNoUnsignedWrap())
      return "overflow flags are outside the modular arithmetic model";
  if (const auto *D = dyn_cast<PossiblyDisjointInst>(&I))
    if (D->isDisjoint())
      return "disjoint flag is outside the modular arithmetic model";
  if (const auto *E = dyn_cast<PossiblyExactOperator>(&I))
    if (E->isExact())
      return "exact flag is outside the modular arithmetic model";
  if (const auto *C = dyn_cast<ICmpInst>(&I))
    if (C->hasSameSign())
      return "samesign flag is outside the model";
  for (const Use &U : I.operands())
    if (isa<UndefValue>(U.get()) || isa<PoisonValue>(U.get()))
      return "undef/poison operand is outside the model";
  return "";
}
std::string eligibleOperationKey(const Instruction &I) {
  if (!I.getType()->isIntegerTy(32) || !flagsReason(I).empty())
    return "";
  if (I.getOpcode() == Instruction::And)
    return "and";
  if (I.getOpcode() == Instruction::Or && !nativeNorInput(I))
    return "or";
  if (I.getOpcode() == Instruction::Mul) {
    const ConstantInt *C = dyn_cast<ConstantInt>(I.getOperand(1));
    if (!C)
      C = dyn_cast<ConstantInt>(I.getOperand(0));
    if (C)
      return "mul:" + std::to_string(C->getZExtValue());
    return "mul";
  }
  return "";
}

static void checkRecipe(const Recipe &R) {
  if ((R.Arity != 1 && R.Arity != 2) || !R.OperationKey || !R.CandidateID ||
      (R.Count && !R.Instructions) || R.Count > 64 ||
      R.Output > R.Arity + R.Count)
    report_fatal_error("LC2K: malformed compiled generated recipe", false);
  if ((StringRef(R.OperationKey) == "and" || StringRef(R.OperationKey) == "or")
          ? R.Arity != 2
          : R.Arity != 1)
    report_fatal_error("LC2K: generated recipe arity mismatch", false);
  for (unsigned I = 0; I < R.Count; ++I)
    if (R.Instructions[I].Opcode > 1 || R.Instructions[I].A > R.Arity + I ||
        R.Instructions[I].B > R.Arity + I)
      report_fatal_error("LC2K: malformed compiled generated recipe reference",
                         false);
}
const Recipe *lookupRecipe(StringRef Key) {
  if (!generatedPoolValid())
    return nullptr;
  // Conservatively preserve every input in both policies.
  const bool PreferRegisters = SynthesisPolicy == RecipePolicy::Registers;
  const bool Sweep = Key == SweepKey.getValue();
  unsigned Shortest = 65;
  if (PreferRegisters)
    for (const Recipe &R : GeneratedRecipes)
      if (Key == R.OperationKey)
        Shortest = std::min(Shortest, R.Count);
  const auto Rank = [PreferRegisters](const Recipe &R) {
    unsigned Demand = R.Demand[(1u << R.Arity) - 1];
    return PreferRegisters ? std::make_tuple(Demand, R.Count, StringRef(R.CandidateID))
                           : std::make_tuple(R.Count, Demand, StringRef(R.CandidateID));
  };
  const Recipe *Best = nullptr;
  for (const Recipe &R : GeneratedRecipes) {
    if (Key != R.OperationKey)
      continue;
    checkRecipe(R);
    if (Sweep && StringRef(R.CandidateID) == SweepCandidateID.getValue()) {
      if (PreferRegisters && R.Count - Shortest > ExtraInstructions)
        report_fatal_error("LC2K candidate sweep exceeds the configured "
                           "extra-instruction bound", false);
      return &R;
    }
    if (PreferRegisters && R.Count - Shortest > ExtraInstructions)
      continue;
    if (!Best || Rank(R) < Rank(*Best))
      Best = &R;
  }
  if (Sweep)
    report_fatal_error("LC2K candidate sweep ID is missing from the verified "
                       "pool for the requested operation", false);
  return Best;
}
Function *getGeneratedMarker(Module &M, StringRef Key, unsigned Arity) {
  SmallVector<Type *, 2> Types(Arity, Type::getInt32Ty(M.getContext()));
  auto *FT = FunctionType::get(Type::getInt32Ty(M.getContext()), Types, false);
  for (Function &F : M)
    if (F.getFunctionType() == FT && F.hasFnAttribute("lc2k.generated.key") &&
        F.getFnAttribute("lc2k.generated.key").getValueAsString() == Key)
      return &F;
  std::string Name = markerPrefix().str() + Key.str();
  for (char &C : Name)
    if (C == ':')
      C = '_';
  // Function::Create chooses a unique name even if a user global has this
  // spelling. Recognition uses the compiler-only attribute, never the spelling.
  Function *F = Function::Create(FT, GlobalValue::ExternalLinkage, Name, M);
  F->addFnAttr("lc2k.generated.key", Key);
  F->setDoesNotAccessMemory();
  F->setDoesNotThrow();
  F->addFnAttr(Attribute::WillReturn);
  F->addFnAttr(Attribute::NoFree);
  F->addFnAttr(Attribute::NoSync);
  return F;
}
std::string operationKeyFromMarker(const Function &F) {
  auto A = F.getFnAttribute("lc2k.generated.key");
  return A.isValid() ? A.getValueAsString().str() : "";
}

void emitSelectionDiagnostic(const Recipe &R, bool StructuredComponent) {
  const bool PreferRegisters = SynthesisPolicy == RecipePolicy::Registers;
  const unsigned Mask = (1u << R.Arity) - 1;
  json::Object O{
      {"operation_key", R.OperationKey},
      {"candidate_id", R.CandidateID},
      {"mode", PreferRegisters ? "synth-regs" : "synth-count"},
      {"extra_instructions", PreferRegisters ? ExtraInstructions.getValue() : 0u},
      {"selection_scope", StructuredComponent ? "structured-mul-component" :
                           StringRef(R.OperationKey) == SweepKey.getValue() ? "candidate-sweep" : "policy"},
      {"preservation_mask", Mask},
      {"instruction_count", R.Count},
      {"register_demand", R.Demand[Mask]},
      {"pool_hash", generatedPoolHash()},
      {"boundary", "selectiondag-marker-lowering-before-allocation"}};
  errs() << "LC2K_RECIPE " << json::Value(std::move(O)) << '\n';
}

static std::string nativeIssue(const Instruction &I) {
  std::string Why = lc2kInstructionIssue(I, true);
  if (Why.empty())
    return "";
  if ((isa<LoadInst>(I) || isa<StoreInst>(I) || isa<GetElementPtrInst>(I)) &&
      (StringRef(Why).contains("address") || StringRef(Why).contains("GEP") ||
       StringRef(Why).contains("constant global")))
    return "blocked:" + Why;
  return "outside:" + Why;
}
static unsigned operationArity(const Instruction &I, StringRef Key) {
  if (Key == "and" || Key == "or" || Key == "mul" || Key == "nor")
    return 2;
  if (Key.starts_with("mul:") || Key == "not")
    return 1;
  unsigned N = 0;
  for (const Use &U : I.operands())
    if (!isa<BasicBlock>(U.get()))
      ++N;
  return N;
}

bool structuredMulAvailable() {
  if (!generatedPoolValid() || !LC2K_STRUCTURED_MUL_VALID ||
      StructuredMulRounds != 32 ||
      StringRef(StructuredMulTemplateID) != "mul32-mask-double-v1" ||
      StringRef(StructuredMulTemplateID) != LC2K_STRUCTURED_TEMPLATE_ID ||
      StringRef(StructuredMulTemplateHash) != LC2K_STRUCTURED_TEMPLATE_HASH ||
      StringRef(StructuredMulAndCandidateID) != LC2K_STRUCTURED_AND_ID ||
      StringRef(StructuredMulProofHash) != LC2K_STRUCTURED_PROOF_HASH)
    return false;
  return structuredMulAndRecipe() != nullptr;
}
const Recipe *structuredMulAndRecipe() {
  // This component has a specific proof for the entire multiplication template.
  for (const Recipe &R : GeneratedRecipes)
    if (StringRef(R.OperationKey) == "and" &&
        StringRef(R.CandidateID) == StructuredMulAndCandidateID) {
      checkRecipe(R);
      return &R;
    }
  return nullptr;
}
StringRef structuredMulTemplateID() { return StructuredMulTemplateID; }
StringRef structuredMulTemplateHash() { return StructuredMulTemplateHash; }
StringRef structuredMulProofHash() { return StructuredMulProofHash; }
json::Object structuredMulDescription(StringRef SiteID, StringRef Boundary) {
  if (!structuredMulAvailable())
    report_fatal_error("LC2K structured mul unavailable: verified template/AND "
                       "component is missing or stale",
                       false);
  return json::Object{{"operation_key", "mul"},
                      {"source_operation", "mul_i32_variable"},
                      {"template_id", structuredMulTemplateID()},
                      {"template_hash", structuredMulTemplateHash()},
                      {"proof_hash", structuredMulProofHash()},
                      {"site_id", SiteID},
                      {"rounds", 32},
                      {"component_candidates",
                       json::Object{{"and", StructuredMulAndCandidateID}}},
                      {"pool_hash", generatedPoolHash()},
                      {"boundary", Boundary}};
}

json::Object discoverOperations(const Module &M) {
  json::Array Rows;
  std::set<std::string> Observed, Eligible, Solved, Outside, Blocked;
  unsigned Occurrences = 0, EligibleOccurrences = 0, SolvedOccurrences = 0;
  std::string ModuleIssue = lc2kModuleAdmissionIssue(M, false, true);
  bool EnvelopeOK = ModuleIssue.empty();
  for (const Function &F : M) {
    unsigned Index = 0;
    for (const BasicBlock &B : F)
      for (const Instruction &I : B) {
        std::string Key = eligibleOperationKey(I), Status,
                    Reason = flagsReason(I);
        bool Native = false;
        unsigned Arity = operationArity(I, Key);
        if (!Reason.empty()) {
          Key = std::string(I.getOpcodeName());
          Status = "outside_model";
        } else if (!Key.empty()) {
          Eligible.insert(Key);
          ++EligibleOccurrences;
          if (!EnvelopeOK) {
            Status = "backend_blocked";
            Reason = ModuleIssue;
          } else if (Key == "mul" && structuredMulAvailable()) {
            Status = "generated_structured";
            ++SolvedOccurrences;
            Solved.insert(Key);
          } else if (Key != "mul" && lookupRecipe(Key)) {
            Status = "generated";
            ++SolvedOccurrences;
            Solved.insert(Key);
          } else {
            Status = "eligible_unsolved";
            Reason = generatedPoolValid()
                         ? "no exported verified recipe for operation"
                         : generatedPoolReason().str();
          }
        } else {
          Key = I.getOpcodeName();
          std::string Why = nativeIssue(I);
          Native = Why.empty();
          if (isNot(I))
            Key = "not";
          if (nativeNorInput(I))
            Key = "nor";
          if (StringRef(Why).consume_front("blocked:")) {
            Status = "backend_blocked";
            Reason = Why.substr(8);
          } else if (!Native) {
            Status = "outside_model";
            Reason =
                StringRef(Why).starts_with("outside:") ? Why.substr(8) : Why;
          } else if (!EnvelopeOK) {
            Status = "backend_blocked";
            Reason = ModuleIssue;
          } else {
            Status = "native";
            Reason = "existing Week 1 target path";
          }
          Arity = operationArity(I, Key);
        }
        if (Status == "outside_model")
          Outside.insert(Key);
        if (Status == "backend_blocked")
          Blocked.insert(Key);
        Observed.insert(Key);
        ++Occurrences;
        json::Array Operands, OperandWidths, Constants, Flags, Candidates;
        for (const Use &U : I.operands()) {
          std::string S;
          raw_string_ostream OS(S);
          U->printAsOperand(OS, false);
          Operands.push_back(OS.str());
          OperandWidths.push_back(U->getType()->isIntegerTy()
                                      ? U->getType()->getIntegerBitWidth()
                                      : 0);
          if (const auto *C = dyn_cast<ConstantInt>(U.get()))
            if (C->getBitWidth() <= 32)
              Constants.push_back(C->getZExtValue());
        }
        if (const auto *O = dyn_cast<OverflowingBinaryOperator>(&I)) {
          if (O->hasNoUnsignedWrap())
            Flags.push_back("nuw");
          if (O->hasNoSignedWrap())
            Flags.push_back("nsw");
        }
        if (const auto *D = dyn_cast<PossiblyDisjointInst>(&I))
          if (D->isDisjoint())
            Flags.push_back("disjoint");
        if (const auto *E = dyn_cast<PossiblyExactOperator>(&I))
          if (E->isExact())
            Flags.push_back("exact");
        if (const auto *C = dyn_cast<ICmpInst>(&I))
          if (C->hasSameSign())
            Flags.push_back("samesign");
        if (Status == "generated")
          Candidates.push_back(lookupRecipe(Key)->CandidateID);
        if (Status == "generated_structured")
          Candidates.push_back(StructuredMulAndCandidateID);
        unsigned Width =
            I.getType()->isIntegerTy() ? I.getType()->getIntegerBitWidth() : 0;
        json::Object Row{{"operation_key", Key},
                         {"word_bits", Width},
                         {"input_count", Arity},
                         {"operands", std::move(Operands)},
                         {"operand_widths", std::move(OperandWidths)},
                         {"constants", std::move(Constants)},
                         {"flags", std::move(Flags)},
                         {"occurrence_count", 1},
                         {"operand_count", I.getNumOperands()},
                         {"function", F.getName()},
                         {"basic_block", B.getName()},
                         {"instruction_index", Index++},
                         {"ir_opcode", I.getOpcodeName()},
                         {"status", Status},
                         {"native_match", Native},
                         {"candidate_ids", std::move(Candidates)},
                         {"search_status", Status == "native" ? "not_needed"
                                           : (Status == "generated" ||
                                              Status == "generated_structured")
                                               ? "verified_pool"
                                               : "not_started"},
                         {"reason", Reason}};
        if (Key == "mul") {
          Row["synthesis_kind"] = "structured_template";
          if (Status == "generated_structured") {
            Row["template_id"] = structuredMulTemplateID();
            Row["component_candidates"] =
                json::Object{{"and", StructuredMulAndCandidateID}};
            Row["verification_evidence"] =
                json::Object{{"template_hash", structuredMulTemplateHash()},
                             {"proof_hash", structuredMulProofHash()},
                             {"rounds", 32}};
          }
        }
        Rows.push_back(std::move(Row));
      }
  }
  return json::Object{
      {"schema_version", 1},
      {"boundary", "lc2k-target-ir-before-generic-codegen"},
      {"target_triple", M.getTargetTriple()},
      {"data_layout", M.getDataLayoutStr()},
      {"pool",
       json::Object{{"status", generatedPoolValid() ? "valid" : "unavailable"},
                    {"hash", generatedPoolHash()},
                    {"reason", generatedPoolReason()}}},
      {"operations", std::move(Rows)},
      {"summary", json::Object{{"observed_keys", Observed.size()},
                               {"observed_occurrences", Occurrences},
                               {"eligible_keys", Eligible.size()},
                               {"eligible_occurrences", EligibleOccurrences},
                               {"solved_keys", Solved.size()},
                               {"solved_occurrences", SolvedOccurrences},
                               {"outside_model_keys", Outside.size()},
                               {"backend_blocked_keys", Blocked.size()}}}};
}

namespace {
struct PrepareRecipes : ModulePass {
  static char ID;
  PrepareRecipes() : ModulePass(ID) {}
  StringRef getPassName() const override {
    return "LC2K preserve observed arithmetic for generated selection";
  }
  bool runOnModule(Module &M) override {
    if (!synthesisEnabled())
      return false;
    SmallVector<Instruction *, 16> Work;
    for (Function &F : M)
      for (BasicBlock &B : F)
        for (Instruction &I : B)
          if (!eligibleOperationKey(I).empty())
            Work.push_back(&I);
    unsigned StructuredSite = 0;
    for (Instruction *I : Work) {
      std::string Key = eligibleOperationKey(*I);
      if (Key == "mul") {
        if (!structuredMulAvailable())
          report_fatal_error(
              "LC2K structured mul unavailable: verified template/AND "
              "component is missing or stale; run offline verify/export",
              false);
        expandStructuredMultiply(*I, StructuredSite++);
        continue;
      }
      const Recipe *R = lookupRecipe(Key);
      if (!R)
        report_fatal_error(Twine("LC2K generated rule unavailable for ") + Key +
                               ": " + generatedPoolReason() +
                               "; run offline discovery/search/verify/export",
                           false);
      SmallVector<Value *, 2> Args;
      if (Key == "and" || Key == "or")
        Args.append({I->getOperand(0), I->getOperand(1)});
      else
        Args.push_back(isa<ConstantInt>(I->getOperand(1)) ? I->getOperand(0)
                                                          : I->getOperand(1));
      Function *Callee = getGeneratedMarker(M, Key, Args.size());
      IRBuilder<> Builder(I);
      auto *Call =
          Builder.CreateCall(Callee, Args, I->getName() + ".generated");
      Call->setDebugLoc(I->getDebugLoc());
      I->replaceAllUsesWith(Call);
      I->eraseFromParent();
    }
    return !Work.empty();
  }
};
char PrepareRecipes::ID;
} // namespace
ModulePass *createRecipePreparationPass() { return new PrepareRecipes(); }
} // namespace llvm::lc2k
