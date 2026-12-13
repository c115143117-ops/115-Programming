"""play.tetris.com bot：以預期得分和盤面安全度選擇落點。

使用方式：
  python tetris_bot_simple.py --check       檢查盤面與 NEXT 辨識
  python tetris_bot_simple.py --play        從全新 Level 1 遊戲開始自動玩
  python tetris_bot_simple.py --self-test   執行不操作滑鼠/鍵盤的測試
"""

import sys
import time
from dataclasses import dataclass

import pyautogui


# 依照目前 Chrome 視窗位於螢幕左側的畫面設定。
# 左上、右上要點在盤面內側的左右邊界，不要點第一格/最後一格的中心。
# 移動或縮放遊戲視窗後，請重新用 capture_coordinates.py 校正。
BOARD_TOP_LEFT = (164, 252)
BOARD_TOP_RIGHT = (364, 252)
# 框住 NEXT 最上面一塊的預覽區。
NEXT_TOP_LEFT = (378, 291)
NEXT_BOTTOM_RIGHT = (411, 325)

ROWS, COLS = 20, 10
START_DELAY = 5            # 切回遊戲的時間；請在 Level 1 開始新遊戲後執行 --play
SETTLE_DELAY = 0.45        # 等硬降/消行動畫
RETRY_DELAY = 0.25         # 盤面不一致時，隔多久再拍一次
RETRY_COUNT = 8            # 最多重新拍幾次（不含第一次）
KEY_DELAY = 0.07           # 不宜太短，避免瀏覽器漏收方向/旋轉按鍵
EMPTY_MAX_SUM = 150        # 黑色是 (0, 0, 0)；容許截圖有少量雜訊
COLOR_DISTANCE = 40
MIN_COLOR_PIXELS = 10
TOP_ROWS_TO_IGNORE = 4     # 畫面上正在下落的新方塊，不算已落地方塊
START_LEVEL = 1
LINES_PER_LEVEL = 10

# 官網顯示的基礎分數；消行分數再乘目前 Level。
LINE_POINTS = {0: 0, 1: 100, 2: 300, 3: 500, 4: 800}
TSPIN_POINTS = {
    (True, 0): 100, (True, 1): 200,
    (False, 0): 400, (False, 1): 800,
    (False, 2): 1200, (False, 3): 1600,
}
COMBO_POINTS = 50
B2B_MULTIPLIER = 1.5

# 每種方塊的初始方向。1 代表有方塊，0 代表空白。
SHAPES = {
    "I": [[1, 1, 1, 1]],
    "J": [[1, 0, 0], [1, 1, 1]],
    "L": [[0, 0, 1], [1, 1, 1]],
    "O": [[1, 1], [1, 1]],
    "S": [[0, 1, 1], [1, 1, 0]],
    "T": [[0, 1, 0], [1, 1, 1]],
    "Z": [[1, 1, 0], [0, 1, 1]],
}

# 這是 NEXT 的顏色，盤面上方塊的顏色不一定相同。
COLORS = {
    "I": (0, 221, 242), "J": (0, 106, 254),
    "L": (254, 127, 0), "O": (255, 233, 2),
    "S": (8, 216, 10), "T": (171, 46, 204), "Z": (228, 33, 11),
}

# 初始方向、順時針轉 1、2、3 次之後的左邊界欄號。
# 遊戲可能因轉向、牆或障礙物而產生位移；實際結果仍須檢查。
START_COLS = {
    "I": [3, 5], "J": [3, 4, 3, 3], "L": [3, 4, 3, 3],
    "O": [4], "S": [3, 4], "T": [3, 4, 3, 3], "Z": [3, 4],
}


def check_settings():
    """座標未填好時停止，避免對錯誤的位置取樣。"""
    points = (BOARD_TOP_LEFT, BOARD_TOP_RIGHT, NEXT_TOP_LEFT, NEXT_BOTTOM_RIGHT)
    if any(p is None for p in points):
        raise ValueError("請先在程式開頭填好盤面與 NEXT 的四個座標。")
    if BOARD_TOP_RIGHT[0] <= BOARD_TOP_LEFT[0]:
        raise ValueError("盤面右上角必須在左上角的右邊。")
    if abs(BOARD_TOP_RIGHT[1] - BOARD_TOP_LEFT[1]) > 2:
        raise ValueError("盤面左右上角高度不同，請重新量測。")
    if (NEXT_BOTTOM_RIGHT[0] <= NEXT_TOP_LEFT[0]
            or NEXT_BOTTOM_RIGHT[1] <= NEXT_TOP_LEFT[1]):
        raise ValueError("NEXT 矩形的座標不正確。")
    size = cell_size()
    if size < 8:
        raise ValueError("盤面量測寬度太小；請重新量左右內側邊界。")
    screen_width, screen_height = pyautogui.size()
    board_bottom = BOARD_TOP_LEFT[1] + size * ROWS
    if (BOARD_TOP_LEFT[0] < 0 or BOARD_TOP_LEFT[1] < 0
            or BOARD_TOP_RIGHT[0] >= screen_width or board_bottom >= screen_height
            or NEXT_BOTTOM_RIGHT[0] >= screen_width
            or NEXT_BOTTOM_RIGHT[1] >= screen_height):
        raise ValueError(
            "座標超出目前螢幕範圍；請確認遊戲視窗位置及 Windows 顯示縮放。"
        )


def cell_center(row, col):
    """第 row 列、第 col 欄的中心點，列和欄都從 0 開始。"""
    size = cell_size()
    x = BOARD_TOP_LEFT[0] + (col + 0.5) * size
    y = BOARD_TOP_LEFT[1] + (row + 0.5) * size
    return round(x), round(y)


def cell_size():
    """遊戲格子是正方形，依盤面寬度推算每格像素數。"""
    return (BOARD_TOP_RIGHT[0] - BOARD_TOP_LEFT[0]) / COLS


def read_board(image):
    """以格子中央的多點多數決判斷佔格，降低格線/縮放造成的漏讀。"""
    board = []
    size = cell_size()
    offset = max(1, round(size * 0.18))
    for row in range(ROWS):
        line = []
        for col in range(COLS):
            x, y = cell_center(row, col)
            points = (
                (x, y), (x - offset, y), (x + offset, y),
                (x, y - offset), (x, y + offset),
            )
            filled = 0
            for point in points:
                rgb = image.getpixel(point)[:3]
                if sum(rgb) > EMPTY_MAX_SUM:
                    filled += 1
            line.append(1 if filled >= 3 else 0)
        board.append(line)
    return board


def read_next(image):
    """掃描 NEXT 第一塊的矩形，票數最多的顏色代表方塊種類。"""
    votes = {name: 0 for name in COLORS}
    for y in range(NEXT_TOP_LEFT[1], NEXT_BOTTOM_RIGHT[1], 2):
        for x in range(NEXT_TOP_LEFT[0], NEXT_BOTTOM_RIGHT[0], 2):
            rgb = image.getpixel((x, y))[:3]
            for name, color in COLORS.items():
                distance = sum((rgb[i] - color[i]) ** 2 for i in range(3))
                if distance <= COLOR_DISTANCE ** 2:
                    votes[name] += 1
                    break
    winner = max(votes, key=votes.get)
    return (winner if votes[winner] >= MIN_COLOR_PIXELS else None), votes


def rotate(shape):
    """順時針旋轉 90 度。"""
    return [list(row) for row in zip(*shape[::-1])]


def rotations(shape):
    """依轉動次數列出不重複的形狀。"""
    result = []
    while shape not in result:
        result.append(shape)
        shape = rotate(shape)
    return result


def fits(board, shape, row, col):
    """這個位置會不會出界或碰到已落地的方塊？"""
    for r in range(len(shape)):
        for c in range(len(shape[0])):
            if shape[r][c]:
                y, x = row + r, col + c
                if y < 0 or y >= ROWS or x < 0 or x >= COLS or board[y][x]:
                    return False
    return True


def drop_row(board, shape, col):
    """從頂端一直往下試，回傳最後停住的列；放不下則回傳 None。"""
    if not fits(board, shape, 0, col):
        return None
    row = 0
    while fits(board, shape, row + 1, col):
        row += 1
    return row


def place_and_clear(board, shape, row, col):
    """複製盤面、放入方塊、消掉滿行；不修改原盤面。"""
    new_board = [line[:] for line in board]
    for r in range(len(shape)):
        for c in range(len(shape[0])):
            if shape[r][c]:
                new_board[row + r][col + c] = 1
    remaining = [line for line in new_board if 0 in line]
    cleared = ROWS - len(remaining)
    return [[0] * COLS for _ in range(cleared)] + remaining, cleared


def count_holes(board):
    """同一欄中，上面已經有方塊的空格稱為洞。"""
    holes = 0
    for col in range(COLS):
        covered = False
        for row in range(ROWS):
            if board[row][col]:
                covered = True
            elif covered:
                holes += 1
    return holes


def detect_initial_piece(board):
    """從全新盤面上唯一的四格連通塊辨識目前方塊及方向。"""
    cells = {(r, c) for r in range(ROWS) for c in range(COLS) if board[r][c]}
    if len(cells) != 4:
        return None

    start = next(iter(cells))
    component = {start}
    stack = [start]
    while stack:
        r, c = stack.pop()
        for neighbor in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if neighbor in cells and neighbor not in component:
                component.add(neighbor)
                stack.append(neighbor)
    if len(component) != 4:
        return None

    top = min(r for r, _ in component)
    left = min(c for _, c in component)
    normalized = sorted((r - top, c - left) for r, c in component)
    for name, shape in SHAPES.items():
        for turns, orientation in enumerate(rotations(shape)):
            expected = sorted(
                (r, c)
                for r, line in enumerate(orientation)
                for c, value in enumerate(line)
                if value
            )
            if normalized == expected:
                return name, turns, top, left, component
    return None


def detect_falling_piece(board):
    """在含有已落地方塊的盤面中，找出上方目前正在下落的四格方塊。"""
    cells = {(r, c) for r in range(ROWS) for c in range(COLS) if board[r][c]}
    components = []
    while cells:
        start = next(iter(cells))
        component = {start}
        stack = [start]
        cells.remove(start)
        while stack:
            r, c = stack.pop()
            for neighbor in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                if neighbor in cells:
                    cells.remove(neighbor)
                    component.add(neighbor)
                    stack.append(neighbor)
        if len(component) == 4 and min(r for r, _ in component) < TOP_ROWS_TO_IGNORE + 5:
            components.append(component)

    if not components:
        return None
    component = min(components, key=lambda group: min(r for r, _ in group))
    top = min(r for r, _ in component)
    left = min(c for _, c in component)
    normalized = sorted((r - top, c - left) for r, c in component)
    for name, shape in SHAPES.items():
        for turns, orientation in enumerate(rotations(shape)):
            expected = sorted(
                (r, c)
                for r, line in enumerate(orientation)
                for c, value in enumerate(line)
                if value
            )
            if normalized == expected:
                return name, turns, top, left, component
    return None


def remove_piece(board, cells):
    result = [line[:] for line in board]
    for row, col in cells:
        result[row][col] = 0
    return result


@dataclass
class Move:
    """一個可行落點，以及該步估計的分數/連擊狀態。"""
    objective: float
    turns: int
    col: int
    row: int
    board: list[list[int]]
    lines: int
    tspin: str | None
    points: int
    combo_after: int
    b2b_after: bool


def place_piece(board, shape, row, col):
    """放入方塊但暫不消行，供 T-Spin 判斷使用。"""
    placed = [line[:] for line in board]
    for r, line in enumerate(shape):
        for c, value in enumerate(line):
            if value:
                placed[row + r][col + c] = 1
    return placed


def clear_full_lines(board):
    remaining = [line for line in board if 0 in line]
    cleared = ROWS - len(remaining)
    return [[0] * COLS for _ in range(cleared)] + remaining, cleared


def detect_tspin(board, turns, row, col, horizontal_shift):
    """依旋轉後 3x3 四角近似判斷 T-Spin；實際遊戲的判定可能略有差異。"""
    if turns % 4 == 0 or horizontal_shift != 0:
        return None

    # T 方塊的旋轉中心在各個裁切方向矩陣中的相對位置。
    pivot_offsets = ((1, 1), (1, 0), (0, 1), (1, 1))
    pivot_row, pivot_col = pivot_offsets[turns % 4]
    center_y, center_x = row + pivot_row, col + pivot_col
    corners = (
        (center_y - 1, center_x - 1), (center_y - 1, center_x + 1),
        (center_y + 1, center_x - 1), (center_y + 1, center_x + 1),
    )
    occupied = []
    for y, x in corners:
        occupied.append(y < 0 or y >= ROWS or x < 0 or x >= COLS or bool(board[y][x]))
    if sum(occupied) < 3:
        return None

    # 朝向方塊尖端的兩個角；兩角都被堵住時按 Full T-Spin 估分。
    front_corners = ((0, 1), (1, 3), (2, 3), (0, 2))[turns % 4]
    return "full" if all(occupied[index] for index in front_corners) else "mini"


def score_move(lines, tspin, drop_cells, level, combo, b2b):
    """依提供的官網計分表計算單步分數及連擊狀態。"""
    difficult_clear = lines == 4 or (tspin is not None and lines > 0)
    if tspin is None:
        base = LINE_POINTS[lines]
    else:
        base = TSPIN_POINTS.get((tspin == "mini", lines), 0)

    if lines > 0 and difficult_clear and b2b:
        base = int(base * B2B_MULTIPLIER)
    line_points = base * level

    combo_after = combo + 1 if lines > 0 else 0
    combo_points = COMBO_POINTS * combo_after * level if lines > 0 else 0
    # 空白鍵每硬降一格 +2；程式不使用軟降，因為每格只有 +1。
    drop_points = 2 * max(0, drop_cells)

    if lines > 0:
        b2b_after = difficult_clear
    else:
        b2b_after = b2b
    return line_points + combo_points + drop_points, combo_after, b2b_after


def column_heights(board):
    heights = []
    for col in range(COLS):
        top = next((row for row in range(ROWS) if board[row][col]), ROWS)
        heights.append(ROWS - top)
    return heights


def evaluate_board(board):
    """盤面安全度估值；分數單位用來與預期得分比較。"""
    heights = column_heights(board)
    aggregate_height = sum(heights)
    holes = count_holes(board)
    bumpiness = sum(abs(heights[i] - heights[i + 1]) for i in range(COLS - 1))
    max_height = max(heights)

    # 淺井可留下四行消除的機會，但不鼓勵過深的井。
    wells = 0
    for col, height in enumerate(heights):
        left = heights[col - 1] if col > 0 else ROWS
        right = heights[col + 1] if col < COLS - 1 else ROWS
        wells += min(6, max(0, min(left, right) - height))

    return (
        -4.0 * aggregate_height
        -95.0 * holes
        -7.0 * bumpiness
        -12.0 * max_height
        +3.0 * wells
    )


def list_moves(board, piece, combo, b2b, level, start_col_override=None):
    """列出方塊所有硬降落點，並計算消行/額外分數。"""
    candidates = []
    for turns, shape in enumerate(rotations(SHAPES[piece])):
        start_col = START_COLS[piece][turns]
        if start_col_override is not None:
            start_col = (
                start_col_override
                + START_COLS[piece][turns]
                - START_COLS[piece][0]
            )
        for col in range(COLS - len(shape[0]) + 1):
            row = drop_row(board, shape, col)
            if row is None:
                continue

            placed = place_piece(board, shape, row, col)
            horizontal_shift = col - start_col
            tspin = detect_tspin(placed, turns, row, col, horizontal_shift) if piece == "T" else None
            after, lines = clear_full_lines(placed)
            if tspin == "mini" and lines >= 2:
                tspin = "full"
            points, combo_after, b2b_after = score_move(
                lines, tspin, row, level, combo, b2b
            )
            candidates.append(Move(
                objective=0.0,
                turns=turns,
                col=col,
                row=row,
                board=after,
                lines=lines,
                tspin=tspin,
                points=points,
                combo_after=combo_after,
                b2b_after=b2b_after,
            ))
    return candidates


def choose_move(
    board, piece, next_piece=None, combo=0, b2b=False, level=1,
    start_col_override=None,
):
    """用當前方塊 + 已知 NEXT 做兩步搜尋，最大化預期分數並避免危險堆疊。"""
    candidates = list_moves(
        board, piece, combo, b2b, level, start_col_override
    )
    best = None
    for move in candidates:
        if next_piece is None:
            objective = move.points + evaluate_board(move.board)
        else:
            future_moves = list_moves(
                move.board, next_piece, move.combo_after, move.b2b_after, level
            )
            if future_moves:
                future = max(
                    candidate.points + evaluate_board(candidate.board)
                    for candidate in future_moves
                )
            else:
                future = -10000
            objective = move.points + 0.8 * future + 0.25 * evaluate_board(move.board)

        if any(any(line) for line in move.board[:TOP_ROWS_TO_IGNORE]):
            objective -= 10000
        move.objective = objective
        if best is None or move.objective > best.objective:
            best = move
    return best


def position_piece(piece, turns, col, start_col_override=None):
    """旋轉並水平移動，但暫不硬降，讓呼叫端先確認位置。"""
    for _ in range(turns):
        pyautogui.press("up")
        time.sleep(KEY_DELAY)
    if start_col_override is None:
        start_col = START_COLS[piece][turns]
    else:
        # 若滑鼠曾移動第一塊，保留它目前的水平偏移，再加上旋轉造成的寬度偏移。
        start_col = (
            start_col_override
            + START_COLS[piece][turns]
            - START_COLS[piece][0]
        )
    distance = col - start_col
    for _ in range(abs(distance)):
        pyautogui.press("right" if distance > 0 else "left")
        time.sleep(KEY_DELAY)


def verify_falling_position(piece, turns, target_col):
    """讀回目前方塊位置；水平偏差時小步修正，錯誤方向則停止。"""
    for _ in range(COLS + 1):
        active = detect_falling_piece(read_board(pyautogui.screenshot()))
        if active is None:
            print("硬降前無法辨識目前方塊，為安全起見不送空白鍵。")
            return False
        actual_piece, actual_turns, _, actual_col, _ = active
        if actual_piece != piece or actual_turns != turns:
            print(
                f"硬降前位置確認失敗：預期 {piece} 方向 {turns}，"
                f"畫面讀到 {actual_piece} 方向 {actual_turns}。"
            )
            return False
        difference = target_col - actual_col
        if difference == 0:
            return True
        pyautogui.press("right" if difference > 0 else "left")
        time.sleep(KEY_DELAY * 1.5)
    print("水平位置連續修正仍不符，為安全起見不硬降。")
    return False


def send_move():
    """硬降目前已確認位置的方塊。"""
    pyautogui.press("space")


def show_board(board):
    print("   0123456789")
    for row, line in enumerate(board):
        print(f"{row:2} " + "".join("#" if cell else "." for cell in line))


def check_board(expected):
    """核對試算盤面；暫時不一致時重拍，回傳（是否一致, 最後的畫面盤面）。"""
    for attempt in range(RETRY_COUNT + 1):
        actual = read_board(pyautogui.screenshot())
        if actual[TOP_ROWS_TO_IGNORE:] == expected[TOP_ROWS_TO_IGNORE:]:
            if attempt > 0:
                print(f"重新檢查第 {attempt} 次後，盤面一致，繼續。")
            return True, actual
        if attempt < RETRY_COUNT:
            print(f"盤面暫時不一致，等待 {RETRY_DELAY} 秒後重新檢查。")
            time.sleep(RETRY_DELAY)
    return False, actual


def report_board_difference(expected, actual):
    """列出比較範圍內的格數與座標差異，方便校正。"""
    expected_cells = sum(sum(row) for row in expected[TOP_ROWS_TO_IGNORE:])
    actual_cells = sum(sum(row) for row in actual[TOP_ROWS_TO_IGNORE:])
    different = [
        (row, col, expected[row][col], actual[row][col])
        for row in range(TOP_ROWS_TO_IGNORE, ROWS)
        for col in range(COLS)
        if expected[row][col] != actual[row][col]
    ]
    print(f"比較區域格數：試算 {expected_cells}、畫面 {actual_cells}。")
    print(f"不同格數：{len(different)}；前 20 格（列,欄,試算,畫面）：{different[:20]}")


def countdown():
    print(
        f"{START_DELAY} 秒後讀取畫面；請開始 Level 1 的新遊戲，"
        "並確認遊戲視窗有鍵盤焦點。"
    )
    time.sleep(START_DELAY)


def inspect_screen():
    """只觀察，不發出遊戲按鍵。"""
    countdown()
    image = pyautogui.screenshot()
    show_board(read_board(image))
    piece, votes = read_next(image)
    print(f"NEXT 辨識結果：{piece}；各顏色票數：{votes}")


def play():
    """從新遊戲目前正在下落的第一塊開始規劃，持續玩到無法安全落塊。"""
    countdown()
    image = pyautogui.screenshot()
    visible_board = read_board(image)
    active = detect_initial_piece(visible_board)
    if active is None:
        occupied = sum(sum(row) for row in visible_board)
        print(f"無法辨識全新盤面上的第一塊：目前取樣到 {occupied} 格，預期恰好 4 格。")
        print("請從 Level 1 新遊戲開始，重新確認盤面座標與鍵盤焦點。")
        show_board(visible_board)
        return
    current, orientation, active_row, active_col, active_cells = active
    if orientation != 0:
        print("第一塊不是預設方向；請重新開始新遊戲，避免操作位置推算錯誤。")
        return
    board = remove_piece(visible_board, active_cells)
    if any(any(line) for line in board):
        print("盤面已有落地方塊；請從全新的 Level 1 遊戲開始。")
        return

    next_piece, _ = read_next(image)
    if next_piece is None:
        print("無法辨識 NEXT，請先執行 --check 並確認預覽框座標。")
        return

    print(f"辨識目前方塊 {current}、NEXT {next_piece}；開始兩步規劃。", flush=True)
    combo = 0
    b2b = False
    total_lines = 0
    estimated_score = 0
    first_move = True

    while True:
        level = START_LEVEL + total_lines // LINES_PER_LEVEL
        move = choose_move(
            board,
            current,
            next_piece,
            combo,
            b2b,
            level,
            start_col_override=active_col if first_move else None,
        )
        if move is None:
            print("沒有可放的位置，停止。")
            return

        if any(any(line) for line in move.board[:TOP_ROWS_TO_IGNORE]):
            print("最佳落點仍會堆到盤面頂端，停止以避免誤操作。")
            return

        spin = f"，{move.tspin} T-Spin" if move.tspin else ""
        print(
            f"{current}：轉 {move.turns} 次，放第 {move.col} 欄、第 {move.row} 列；"
            f"消 {move.lines} 行{spin}，估計 +{move.points} 分"
            f"（策略值 {move.objective:.1f}）",
            flush=True,
        )
        position_piece(
            current,
            move.turns,
            move.col,
            start_col_override=active_col if first_move else None,
        )
        if not verify_falling_position(current, move.turns, move.col):
            print("尚未硬降；請檢查盤面座標、按鍵焦點及 START_COLS。")
            return
        send_move()
        time.sleep(SETTLE_DELAY)
        matches, actual = check_board(move.board)
        if not matches:
            print("重新檢查後，實際盤面仍與試算不同，停止。請檢查座標、按鍵和等待時間。")
            report_board_difference(move.board, actual)
            print("試算盤面：")
            show_board(move.board)
            print("畫面盤面（上方可能包含正在下落的方塊）：")
            show_board(actual)
            return

        board = move.board
        combo = move.combo_after
        b2b = move.b2b_after
        total_lines += move.lines
        estimated_score += move.points
        new_level = START_LEVEL + total_lines // LINES_PER_LEVEL
        if new_level > level:
            print(f"已消除 {total_lines} 行；推估升至 Level {new_level}。")

        current = next_piece
        next_piece, _ = read_next(pyautogui.screenshot())
        if next_piece is None:
            print("無法辨識下一塊，停止。")
            return
        first_move = False
        print(
            f"累計估分 {estimated_score}、消行 {total_lines}、"
            f"Combo {combo}、B2B {'ON' if b2b else 'OFF'}。",
            flush=True,
        )


def demo():
    """不讀取螢幕、不按鍵，示範在一個盤面試放 T。"""
    board = [[0] * COLS for _ in range(ROWS)]
    board[-1] = [1, 1, 1, 0, 0, 0, 1, 1, 1, 1]
    print("試算前：")
    show_board(board)
    move = choose_move(board, "T", "I")
    if move is None:
        print("沒有可行落點。")
        return
    print(
        f"T：轉 {move.turns} 次，放第 {move.col} 欄、第 {move.row} 列，"
        f"消 {move.lines} 行，估計 +{move.points} 分"
    )
    print("試算後：")
    show_board(move.board)


def self_test():
    """不讀取螢幕、不送按鍵的基本回歸檢查。"""
    points, combo, b2b = score_move(1, None, 0, level=1, combo=0, b2b=False)
    assert (points, combo, b2b) == (150, 1, False)

    points, combo, b2b = score_move(4, None, 0, level=2, combo=1, b2b=True)
    assert (points, combo, b2b) == (2600, 2, True)

    points, combo, b2b = score_move(0, "full", 0, level=3, combo=2, b2b=True)
    assert (points, combo, b2b) == (1200, 0, True)

    active = [[0] * COLS for _ in range(ROWS)]
    for r, c in ((0, 4), (1, 3), (1, 4), (1, 5)):
        active[r][c] = 1
    detected = detect_initial_piece(active)
    assert detected is not None and detected[0] == "T" and detected[1] == 0

    empty = [[0] * COLS for _ in range(ROWS)]
    for piece in SHAPES:
        move = choose_move(empty, piece, "T")
        assert move is not None and len(move.board) == ROWS

    tetris_well = [[0] * COLS for _ in range(ROWS)]
    for row in range(ROWS - 4, ROWS):
        tetris_well[row] = [1] * COLS
        tetris_well[row][4] = 0
    move = choose_move(tetris_well, "I")
    assert move is not None and move.lines == 4
    print("Self-test 通過：計分、連擊/B2B、方塊辨識與兩步選位。")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 1:
            demo()
        elif sys.argv[1:] == ["--check"]:
            check_settings()
            inspect_screen()
        elif sys.argv[1:] == ["--play"]:
            check_settings()
            play()
        elif sys.argv[1:] == ["--self-test"]:
            self_test()
        else:
            print("用法：不加參數試算，或使用 --check / --play / --self-test")
    except (pyautogui.FailSafeException, KeyboardInterrupt):
        print("\n已停止。")
    except ValueError as error:
        print(f"設定有誤：{error}")
