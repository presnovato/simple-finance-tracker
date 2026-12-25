"""Общий сервис детерминированного создания финансовой операции."""

from datetime import date
from decimal import Decimal

from finance_bot.core.credit_cards import parse_credit_card_command
from finance_bot.database import queries


class MissingCard(ValueError):
    pass


async def resolve_card_command(
    *,
    type_: str,
    amount: Decimal,
    category: str | None,
    comment: str | None,
    transfer_direction: str | None,
) -> tuple[dict, dict] | None:
    """Разбирает комментарий с тегом карты и находит активную карту."""
    if not (comment and "#кредитка_" in comment.casefold()):
        return None
    command = parse_credit_card_command(f"{amount} {comment}")
    if command and command["status"] == "repayment":
        # Older TMA clients submit repayments as uncategorized expenses.
        if not ((type_ == "перевод" and transfer_direction == "out")
                or (type_ == "расход" and category == "Прочее")):
            raise queries.DebtPaymentError("Для погашения выбери исходящий перевод")
    else:
        command = parse_credit_card_command(f"{category or ''} {amount} {comment}")
        if not command or command["status"] != "purchase" or type_ != "расход" or not category:
            raise queries.DebtPaymentError("Проверь тег карты, тип операции и категорию")
    card = await queries.find_credit_card(command["tag"])
    if card is None:
        raise MissingCard(f"нет активной карты #кредитка_{command['tag']}")
    return command, card


async def create_operation(
    *,
    op_date: date,
    type_: str,
    amount: Decimal,
    category: str | None,
    comment: str | None,
    account: str | None,
    transfer_direction: str | None,
    source: str,
    check_duplicate: bool = False,
) -> tuple[dict, int | None]:
    """Создаёт операцию и возвращает её публичную строку и дубль, если он есть."""
    duplicate_id = None
    if check_duplicate:
        duplicate_id = await queries.find_possible_duplicates(
            op_date, amount, type_, category
        )

    card_command = await resolve_card_command(
        type_=type_, amount=amount, category=category,
        comment=comment, transfer_direction=transfer_direction,
    )
    if card_command is not None:
        command, card = card_command
        operation, _ = await queries.post_card_operation(
            debt_id=card["id"], effect=command["status"], amount=amount,
            op_date=op_date, category=command["category"], comment=comment,
            source="tma-карта" if source == "tma-ручной" else source,
        )
        return operation, duplicate_id

    operation_id = await queries.insert_operation(
        op_date=op_date,
        type_=type_,
        amount=amount,
        category=category,
        comment=comment,
        account=account,
        source=source,
        needs_review=False,
        transfer_direction=transfer_direction,
    )
    operation = await queries.get_operation(operation_id)
    if operation is None:
        raise RuntimeError("Не удалось прочитать созданную операцию")
    return operation, duplicate_id
