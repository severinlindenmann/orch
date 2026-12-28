@testable import OrchMobile

/// ORCH-4240 (step 4 of the smoothness plan): the most each everyday moment of `PerfWorkTests` may do. A count over its
/// budget fails CI. A kind that is not named has the budget 0.
///
/// Baselines: CI run 52261270316 (28 Dec 2026, three passes, the same counts each time; markdown: the first, cold pass).
/// There are no iPhone baselines; these are the test Macs' counts, not milliseconds. Signature checks, cache drops and
/// disk work are the app's own logic and have no room; redraw, rebuild and parse counts have about a quarter, as iOS
/// may draw a little differently. Raising a number: only with the reason in the pull request.
enum PerfBudgets {
    typealias Budget = [PerfCount.Kind: Int]

    static let moments: [String: Budget] = [
        "a_first_load": [.envelopeCheck: 120, .cacheDrop: 1, .derivedBuild: 2],
        "b_quiet_poll": [:],
        "c_one_new_message": [.envelopeCheck: 1, .cacheDrop: 1, .derivedBuild: 7],
        "d_read_mark": [.derivedBuild: 5],
        "e_open_300_message_chat": [.derivedBuild: 3, .markdownParse: 66, .bubbleBody: 64, .chatBody: 4, .chatRow: 255],
        "f_quiet_poll_chat_open": [:],
        "g_new_message_chat_open": [.envelopeCheck: 1, .cacheDrop: 1, .derivedBuild: 9, .markdownParse: 2, .bubbleBody: 1,
                                    .chatBody: 2, .chatRow: 130],
        "h_read_mark_elsewhere_chat_open": [.derivedBuild: 3],
        "i_idle_chat_open": [:],
        "j_cold_start_from_snapshot": [:],
        "k_open_120_message_chat": [.derivedBuild: 2, .bubbleBody: 150, .chatBody: 4, .chatRow: 600],
        "l_poll_last_contact_moved_120_open": [:],
        "m_new_message_120_open": [.envelopeCheck: 1, .cacheDrop: 1, .derivedBuild: 9, .markdownParse: 6, .bubbleBody: 1,
                                   .chatBody: 2, .chatRow: 303],
        "n_send_a_text_120_open": [.cacheDrop: 3, .derivedBuild: 24, .bubbleBody: 3, .chatBody: 4, .chatRow: 1068],
        "o_reopen_120_message_chat": [.derivedBuild: 2, .bubbleBody: 153, .chatBody: 4, .chatRow: 610],
        "p_last_contact_moved_list_and_chat_read": [.chatRow: 305],
        "q_a_minute_passes_list_and_chat_read": [.derivedBuild: 2],
        "r_open_20_long_texts": [.derivedBuild: 2, .markdownParse: 125, .bubbleBody: 25, .chatBody: 4, .chatRow: 100],
        "s_reopen_20_long_texts": [.bubbleBody: 25, .chatBody: 4, .chatRow: 100],
        "t_read_mark_elsewhere_chat_open": [.derivedBuild: 3],
        "u_read_mark_list_open": [.derivedBuild: 2, .listRow: 1],
        "v_new_message_list_open": [.envelopeCheck: 1, .cacheDrop: 1, .derivedBuild: 57, .listRow: 1],
        "w_new_message_first_chat_open": [.envelopeCheck: 1, .cacheDrop: 1, .derivedBuild: 9, .markdownParse: 8, .bubbleBody: 1,
                                          .chatBody: 2, .chatRow: 303],
    ]

    /// What is over budget, one line each. A moment without a budget is itself a break: a new one gets its numbers here.
    static func broken(_ moment: String, _ counts: [String: Int], budgets: [String: Budget] = moments) -> [String] {
        guard let budget = budgets[moment] else { return ["\(moment) has no budget: add one in PerfBudgets.swift"] }
        return PerfCount.Kind.allCases.compactMap { kind in
            let n = counts[kind.rawValue] ?? 0, most = budget[kind] ?? 0
            return n > most ? "\(moment): \(kind.rawValue) is \(n), the budget is \(most)" : nil
        }
    }
}
