"""Plain-words usage errors instead of argparse's own text, for orch and for every add-on's command line.

Make the top parser a PlainParser: argparse gives each command below it the same class."""

from __future__ import annotations

import argparse
import ast
import re

QUOTED = r"""('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""  # a value as argparse quotes it (repr)


class PlainParser(argparse.ArgumentParser):
    _reached = None  # the parser of the last command read: `orch ticket show` when that is what was typed

    def parse_known_args(self, args=None, namespace=None):
        PlainParser._reached = self  # the top parser first, then each command below it as argparse walks down
        return super().parse_known_args(args, namespace)

    def error(self, message):
        if message.startswith("unrecognized arguments:") and isinstance(PlainParser._reached, PlainParser):
            # argparse reports an extra word through the top parser: name the help of the command itself
            self.exit(2, f"{message}. Run {PlainParser._reached.prog} --help.\n")
        opt = re.search(r"^argument (-[^\s:/]+): invalid choice: " + QUOTED, message)
        if opt:  # a wrong value for an option is not a command
            flag, value = opt.group(1), ast.literal_eval(opt.group(2))
            choices = next((a.choices for a in self._actions if flag in a.option_strings), None) or ()
            names = ", ".join(map(str, choices))
            self.exit(2, f'"{value}" is not a value for {flag}. Choose one of: {names}.\n')
        sp = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
        m = re.search(r"invalid choice: '([^']*)'", message)
        if m:
            named = re.match(r"argument ([^:]+): invalid choice", message)
            if named and (sp is None or named.group(1) not in (sp.dest, sp.metavar)):
                # a fixed-choice value of this command (orch ticket kind <id> <name>), not a command
                takes = next(
                    (a.choices for a in self._actions if named.group(1) in (a.dest, a.metavar) and a.choices),
                    (),
                )
                names = ", ".join(map(str, takes))
                self.exit(2, f'"{m.group(1)}" is not a value for {self.prog}. Choose one of: {names}.\n')
            self.exit(2, f'"{m.group(1)}" is not an {self.prog} command. Run {self.prog} --help.\n')
        m = re.search(r"required: (.*)", message)
        if m and sp is not None and m.group(1) in (sp.dest, sp.metavar):  # a command is missing, not a value
            seen: set[int] = set()  # an alias names the same command once
            hidden = getattr(sp, "_hidden", set())
            names = ", ".join(
                n for n, c in sp.choices.items() if n not in hidden and not (id(c) in seen or seen.add(id(c)))
            )
            self.exit(
                2, f"Say what to do: {self.prog} <command>, one of: {names}.\nMore help: {self.prog} --help\n"
            )
        if m:
            usage = self.format_usage().replace("usage: ", "").strip()
            self.exit(2, f"Missing {m.group(1)}. Usage: {usage}\nMore help: {self.prog} --help\n")
        number = re.match(r"argument ([^:]+): invalid int value: (.+)$", message, re.S)
        if number:  # a word where a number belongs (ORCH-6531)
            flag = number.group(1)
            where = f" for {flag}" if flag.startswith("-") else ""
            wrong = ast.literal_eval(number.group(2))
            self.exit(2, f'"{wrong}" is not a whole number{where}. Run {self.prog} --help.\n')
        self.exit(2, f"{message}. Run {self.prog} --help.\n")
