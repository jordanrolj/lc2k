// Offline enumeration of live, ordered SSA programs at one exact length.
// Output is a shortlist for 32-bit solver verification by search_longer.py.
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace {
constexpr int MaxLength = 12;
constexpr int MaxValues = MaxLength + 3;
enum class Grammar { Add, GrowingAdd, Affine, Accumulator, Boolean };

struct Instruction {
  bool IsNor;
  int Left;
  int Right;
};

struct Samples {
  uint32_t First;
  uint32_t Second;
};

struct Profile {
  uint64_t Matches = 0;
  std::vector<std::vector<Instruction>> Examples;
};

using Clock = std::chrono::steady_clock;

template <Grammar G> class Search {
  static constexpr int Arity = G == Grammar::Boolean ? 2 : 1;
  static constexpr bool AddOnly = G == Grammar::Add || G == Grammar::GrowingAdd;
  using ProfileKey = std::tuple<std::string, std::array<int, 4>, int, int>;

  const int Length;
  const uint64_t Budget;
  const Clock::time_point Deadline;
  const std::vector<uint32_t> Targets;
  std::array<Samples, MaxValues> Values{};
  std::array<Instruction, MaxLength> Code{};
  std::map<ProfileKey, Profile> Profiles;
  uint64_t Extensions = 0;
  uint64_t CompletePrograms = 0;
  const char *Stop = nullptr;

  static unsigned bit(int Value) { return 1u << Value; }

  void keep(const std::string &Key) {
    std::array<int, 4> Peaks{};
    const int Output = Arity + Length;
    for (int Mask = 0; Mask < (1 << Arity); ++Mask) {
      unsigned Live = (unsigned(Mask) << 1) | bit(Output);
      int Peak = __builtin_popcount(Live);
      for (int Index = Length - 1; Index >= 0; --Index) {
        const auto &Step = Code[Index];
        Live &= ~bit(Arity + Index + 1);
        Live |= (bit(Step.Left) | bit(Step.Right)) & ~1u;
        Peak = std::max(Peak, __builtin_popcount(Live));
      }
      Peaks[Mask] = Peak;
    }
    std::array<int, MaxValues> Depth{};
    int Nors = 0;
    for (int Index = 0; Index < Length; ++Index) {
      const auto &Step = Code[Index];
      Depth[Arity + Index + 1] = 1 + std::max(Depth[Step.Left], Depth[Step.Right]);
      Nors += Step.IsNor;
    }
    auto &Group = Profiles[{Key, Peaks, Depth[Output], Nors}];
    ++Group.Matches;
    if (Group.Examples.size() < 2)
      Group.Examples.emplace_back(Code.begin(), Code.begin() + Length);
  }

  void match(Samples Output) {
    ++CompletePrograms;
    if constexpr (G == Grammar::Boolean) {
      const auto [X0, X1] = Values[1];
      const auto [Y0, Y1] = Values[2];
      if (Output.First == (X0 & Y0) && Output.Second == (X1 & Y1))
        keep("and");
      if (Output.First == (X0 | Y0) && Output.Second == (X1 | Y1))
        keep("or");
    } else if (Output.First == 0 &&
               std::binary_search(Targets.begin(), Targets.end(), Output.Second)) {
      keep("mul:" + std::to_string(Output.Second));
    }
  }

  void extend(int Index, unsigned Unused, uint32_t Largest, bool IsNor, int Left,
              int Right) {
    if (Extensions == Budget) {
      Stop = "extension_budget";
      return;
    }
    if ((Extensions & 0xffffu) == 0 && Clock::now() >= Deadline) {
      Stop = "time_budget";
      return;
    }
    ++Extensions;
    const unsigned UnusedEarlier = Unused & ~(bit(Left) | bit(Right));
    const int Remaining = Length - Index - 1;
    // Joining two unused values into one result reduces the unused count by
    // at most one. Each prior definition must reach the final result.
    if (__builtin_popcount(UnusedEarlier) > Remaining)
      return;
    const Samples A = Values[Left];
    const Samples B = Values[Right];
    const Samples Value = IsNor ? Samples{~(A.First | B.First), ~(A.Second | B.Second)}
                                : Samples{A.First + B.First, A.Second + B.Second};
    if constexpr (AddOnly) {
      // Positive coefficients grow monotonically along each use. At these
      // lengths no coefficient wraps, so a live value cannot exceed the goal.
      if (Value.Second > Targets.back())
        return;
    }
    if constexpr (G == Grammar::GrowingAdd) {
      Largest = std::max(Largest, Value.Second);
      // Doubling the largest available coefficient at every later step is
      // the fastest possible growth. Prune only when no target is reachable.
      if ((Largest << Remaining) < Targets.front())
        return;
    }
    const int Destination = Arity + Index + 1;
    Code[Index] = {IsNor, Left, Right};
    Values[Destination] = Value;
    if (Remaining == 0)
      match(Value);
    else
      step(Index + 1, UnusedEarlier | bit(Destination), Largest);
  }

  void step(int Index, unsigned Unused, uint32_t Largest) {
    const int Destination = Arity + Index + 1;
    if constexpr (G == Grammar::Accumulator) {
      // Preserve the original input and use only one other live register. All
      // remaining operations must read the accumulator so work stays live.
      const int Accumulator = Destination - 1;
      extend(Index, Unused, Largest, false, 1, Accumulator);
      if (!Stop && Index > 0)
        extend(Index, Unused, Largest, false, Accumulator, Accumulator);
      if (!Stop && Index == 0)
        extend(Index, Unused, Largest, true, 0, 0);
      if (!Stop)
        extend(Index, Unused, Largest, true, 0, Accumulator);
      return;
    }
    const int FirstReference = G == Grammar::Boolean ? 0 : 1;
    for (int Left = FirstReference; Left < Destination && !Stop; ++Left) {
      for (int Right = Left; Right < Destination && !Stop; ++Right) {
        extend(Index, Unused, Largest, false, Left, Right);
        if constexpr (G == Grammar::Boolean)
          if (!Stop)
            extend(Index, Unused, Largest, true, Left, Right);
      }
    }
    if constexpr (G == Grammar::Affine)
      for (int Right = 0; Right < Destination && !Stop; ++Right)
        extend(Index, Unused, Largest, true, 0, Right);
  }

public:
  Search(int Length, uint64_t Budget, int Seconds, std::vector<uint32_t> Targets)
      : Length(Length), Budget(Budget),
        Deadline(Clock::now() + std::chrono::seconds(Seconds)),
        Targets(std::move(Targets)) {}

  void run() {
    if constexpr (G == Grammar::Boolean) {
      Values[1] = {0xb32a9e75u, 0xca6170f8u};
      Values[2] = {0x6f2dd46bu, 0x9b4ab8c7u};
    } else {
      // ADD and NOR(0,v) both preserve affine functions a*x+b mod 2^32.
      // Their values at 0 and 1 determine both coefficients exactly.
      Values[1] = {0, 1};
    }
    const auto Started = Clock::now();
    step(0, 0, 1);
    uint64_t Matches = 0;
    for (const auto &[Key, Group] : Profiles)
      Matches += Group.Matches;
    std::cout << "summary\t" << (Stop ? Stop : "complete") << '\t' << Extensions
              << '\t' << CompletePrograms << '\t' << Matches << '\t'
              << Profiles.size() << '\t'
              << std::chrono::duration<double>(Clock::now() - Started).count() << '\n';
    for (const auto &[Profile, Group] : Profiles) {
      const auto &[Key, Peaks, Depth, Nors] = Profile;
      for (const auto &Example : Group.Examples) {
        std::cout << Key << '\t' << Depth << '\t' << Nors << '\t' << Group.Matches;
        for (int Mask = 0; Mask < (1 << Arity); ++Mask)
          std::cout << '\t' << Peaks[Mask];
        for (const auto &Step : Example)
          std::cout << '\t' << (Step.IsNor ? "NOR" : "ADD") << ','
                    << Step.Left << ',' << Step.Right;
        std::cout << '\n';
      }
    }
  }
};
} // namespace

int main(int Argc, char **Argv) {
  try {
    if (Argc < 5)
      throw std::invalid_argument("usage: search_longer GRAMMAR LENGTH EXTENSIONS SECONDS [MULTIPLIERS...]");
    const std::string Mode = Argv[1];
    const int Length = std::stoi(Argv[2]);
    const uint64_t Budget = std::stoull(Argv[3]);
    const int Seconds = std::stoi(Argv[4]);
    if (Length < 1 || Length > MaxLength || Budget < 1 || Seconds < 1)
      throw std::invalid_argument("length, extension budget, or time limit is invalid");
    std::vector<uint32_t> Targets;
    for (int Index = 5; Index < Argc; ++Index) {
      const uint64_t Target = std::stoull(Argv[Index]);
      if (Target > UINT32_MAX)
        throw std::invalid_argument("multiplier outside unsigned 32-bit range");
      Targets.push_back(static_cast<uint32_t>(Target));
    }
    std::sort(Targets.begin(), Targets.end());
    if (Mode == "add" && !Targets.empty())
      Search<Grammar::Add>(Length, Budget, Seconds, Targets).run();
    else if (Mode == "add-high" && !Targets.empty())
      Search<Grammar::GrowingAdd>(Length, Budget, Seconds, Targets).run();
    else if (Mode == "affine" && !Targets.empty())
      Search<Grammar::Affine>(Length, Budget, Seconds, Targets).run();
    else if (Mode == "accumulator" && !Targets.empty())
      Search<Grammar::Accumulator>(Length, Budget, Seconds, Targets).run();
    else if (Mode == "boolean" && Targets.empty())
      Search<Grammar::Boolean>(Length, Budget, Seconds, Targets).run();
    else
      throw std::invalid_argument("unknown grammar or missing/unexpected multipliers");
  } catch (const std::exception &Error) {
    std::cerr << Error.what() << '\n';
    return 1;
  }
}
