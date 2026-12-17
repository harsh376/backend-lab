from collections.abc import Generator


class MarkdownService:
    def __init__(self):
        pass

    def _parse_lines(self, text: str) -> Generator[tuple[int, str]]:
        """
        L: total chars of input
        Time: O(L)
        Space: O(longest line)
        """
        for line in text.splitlines():
            content = line.lstrip("#")
            depth = len(line) - len(content)

            is_heading = depth > 0 and content.startswith(" ")
            if is_heading:
                yield depth, content.lstrip(" ")
            else:
                yield 0, line

    def build_index(self, text: str) -> list[str]:
        """
        L: total chars of input
        n: lines
        H: headings
        d: max stack depth

        Time: O(L + H.d)
        Space: O(d)
        """
        result = []
        buffer = []
        stack = []  # (depth, content)

        def flush():
            path = " > ".join([n for _, n in stack]) if stack else "(root)"
            buffer_str = "".join(buffer)
            result.append(f"{path} | {buffer_str}")
            buffer.clear()

        for depth, content in self._parse_lines(text):
            is_heading = depth > 0
            if is_heading:
                flush()
                while stack and stack[-1][0] >= depth:
                    stack.pop()
                stack.append((depth, content))
            else:
                buffer.append(f"{content}\n")
        flush()
        return result

    def search(self, index: list[str], query: str):
        """
        search(index, "mileage")
        Tax Guide > Deductions > Mileage | Rate is 58 cents per mile.
        Tax Guide > Deductions > Mileage | Keep a mileage log.
        Audit Checklist | Confirm mileage log exists.

        search(index, "credit")   ->  ["Tax Guide > Credits | Child tax credit."]
        search(index, "vat")      ->  []
        """
        results = []
        parsed_query = query.strip().lower()
        for row in index:
            if parsed_query in row.lower():
                results.append(row)
        return results


class AccountsService:
    def __init__(self):
        pass

    def _parse_lines(
        self, text: str
    ) -> Generator[tuple[int, str, int] | tuple[int, str, None]]:

        for line in text.splitlines():
            clean_line = line.lstrip(" ")
            depth = len(line) - len(clean_line)

            tokens = clean_line.split(":")
            value = None
            if len(tokens) > 1:
                value = int(tokens[1].strip())

            if value is None:
                yield depth, clean_line, None
            else:
                yield depth, tokens[0].strip(), value

    def totals(self, text: str) -> dict:
        """
        - Push frame when we hit a section (i.e doesn't have value)
        - when value, we update top of stack's total

        Time: O(L + H.d)
        Space: O(d)
        """
        results = {}
        stack = []  # [depth, name, total]

        def close_top():
            """Pop from stack and add to parent's total"""
            path = " > ".join([n for _, n, _ in stack])
            depth, name, total = stack.pop()
            results[path] = total
            if stack:
                stack[-1][2] += total

        for depth, name, value in self._parse_lines(text):
            while stack and stack[-1][0] >= depth:
                close_top()
            # Push frame for new heading with no value
            if value is None:
                stack.append([depth, name, 0])
            elif stack:
                # Update current frame's total
                stack[-1][2] += value
        while stack:
            close_top()

        return results


class LogsService:
    def __init__(self):
        pass

    def errors(self, text: str) -> dict[str, int]:
        """
        - BEGIN pushes a frame; END pops it and rolls its count into the parent
        - ERROR increments the top frame; errors outside any job are ignored

        L: total chars of input
        J: jobs
        d: max nesting depth

        Time: O(L + J.d)
        Space: O(d) for the stack, O(J.d) for the result keys
        """
        results = {}
        stack = []  # [name, errors]

        def close_top():
            """Pop from stack and add to parent's errors"""
            path = " > ".join(name for name, _ in stack)
            _, count = stack.pop()
            results[path] = count
            if stack:
                stack[-1][1] += count

        for line in text.splitlines():
            if line.startswith("BEGIN "):
                stack.append([line.removeprefix("BEGIN ").strip(), 0])
            elif line.startswith("END ") and stack:
                close_top()
            elif line.startswith("ERROR") and stack:
                stack[-1][1] += 1

        return results
