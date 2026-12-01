from __future__ import annotations

from semantic.coercion import coerce, guarded
from semantic.core import (
    STATUS_COMPLETO,
    STATUS_INCOMPLETO,
    STATUS_INVALIDO,
    Detection,
    PatternMatch,
)
from semantic.registry import register

PATTERN = "phase"


@register(PATTERN)
class PhaseDetector:
    pattern = PATTERN

    @guarded
    def detect(self, ctx) -> Detection:
        detection = Detection()
        phases = ctx.by_stereotype(PATTERN)
        if not phases:
            return detection

        self._validate_parents(ctx, detection, phases)

        handled: set[str] = set()
        for genset in ctx.gensets:
            if not ctx.specifics(genset):
                continue
            if ctx.dominant_stereotype(genset) != PATTERN:
                continue
            detection.patterns.append(self._check_genset(ctx, detection, genset))
            handled.update(ctx.specifics(genset))

        self._uncovered(ctx, detection, phases, handled)
        return detection

    @staticmethod
    def _ancestors(ctx, name: str) -> list[str]:
        """Retorna todos os ancestrais declarados, sem repetir ou entrar em ciclos."""
        ancestors: list[str] = []
        visited: set[str] = set()
        pending = list(ctx.parents_of(name))

        while pending:
            parent = pending.pop(0)
            if parent in visited:
                continue
            visited.add(parent)
            if not ctx.is_class(parent):
                continue
            ancestors.append(parent)
            pending.extend(ctx.parents_of(parent))

        return ancestors

    def _kind_ancestors(self, ctx, name: str) -> list[str]:
        return [
            ancestor for ancestor in self._ancestors(ctx, name)
            if ctx.stereotype_of(ancestor) == "kind"
        ]

    def _validate_parents(self, ctx, detection, phases) -> None:
        for decl in phases:
            name = decl.get("name")
            line = decl.get("line") or ctx.line_of(name)
            parents = ctx.parents_of(name)

            if not parents:
                detection.coercions.append(coerce(
                    "ODP_PHASE_SEM_PAI", line,
                    f"A phase {name} não especializa nenhuma classe.",
                    f"Declare como 'phase {name} specializes <Kind>'.",
                ))
                continue

            unknown_parents = [parent for parent in parents if not ctx.is_class(parent)]
            for parent in unknown_parents:
                detection.coercions.append(coerce(
                    "ODP_PHASE_PAI_DESCONHECIDO", line,
                    f"A phase {name} especializa {parent}, que não foi declarado.",
                    f"Declare a classe {parent} ou corrija o nome em "
                    f"'phase {name} specializes {parent}'.",
                ))

            if not self._kind_ancestors(ctx, name) and not unknown_parents:
                detection.coercions.append(coerce(
                    "ODP_PHASE_PAI_NAO_KIND", line,
                    f"A phase {name} não possui um kind entre seus ancestrais.",
                    f"Garanta que a hierarquia de {name} tenha um kind como ancestral.",
                ))

    def _check_genset(self, ctx, detection, genset) -> PatternMatch:
        general = genset.get("general")
        specifics = list(dict.fromkeys(ctx.specifics(genset)))
        gname = genset.get("name") or "(sem nome)"
        line = ctx.genset_line(genset)
        status = STATUS_COMPLETO

        if not ctx.is_class(general):
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_GENERAL_DESCONHECIDO", line,
                f"O genset {gname} usa '{general}' como general, mas ele não foi declarado.",
                f"Declare '{general}' ou corrija o campo 'general' do genset {gname}.",
            ))
        elif ctx.stereotype_of(general) != "kind":
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_GENERAL_NAO_KIND", line,
                f"O general {general} do genset {gname} não é um kind.",
                f"Use um kind como general do genset {gname}.",
            ))

        valid_specifics = [
            name for name in specifics
            if ctx.stereotype_of(name) == PATTERN and general in self._ancestors(ctx, name)
        ]
        bad = [name for name in specifics if name not in valid_specifics]
        if bad:
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_GENSET_MEMBRO", line,
                f"O genset {gname} lista em 'specifics' nomes que não são phases "
                f"de {general}: {', '.join(bad)}.",
                f"Mantenha só phases declaradas com 'phase <Nome> specializes {general}'.",
            ))

        if len(valid_specifics) < 2:
            status = STATUS_INCOMPLETO if status != STATUS_INVALIDO else STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_SEM_IRMA", line,
                f"O genset {gname} precisa conter ao menos duas phases irmãs.",
                f"Acrescente outra phase que especialize {general} e liste-a em 'specifics'.",
            ))

        has_disjoint = ctx.has_modifier(genset, "disjoint")
        has_overlapping = ctx.has_modifier(genset, "overlapping")
        if has_overlapping:
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_OVERLAPPING", line,
                f"O genset {gname} declara 'overlapping', mas phases são disjuntas.",
                f"Troque 'overlapping' por 'disjoint' no genset {gname}.",
            ))
        elif not has_disjoint:
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_DISJOINT", line,
                f"O genset {gname} agrupa phases mas não declara 'disjoint'.",
                f"Acrescente 'disjoint' antes de 'genset {gname}'.",
            ))

        if ctx.has_modifier(genset, "complete") and ctx.has_modifier(genset, "incomplete"):
            status = STATUS_INVALIDO
            detection.coercions.append(coerce(
                "ODP_PHASE_COMPLETUDE_CONFLITANTE", line,
                f"O genset {gname} declara 'complete' e 'incomplete' ao mesmo tempo.",
                "Escolha apenas 'complete' ou 'incomplete'.",
            ))

        return PatternMatch(
            pattern=PATTERN,
            status=status,
            lines=ctx.lines_for(general, *specifics),
            participants={
                "general": general,
                "specifics": specifics,
                "genset": genset.get("name"),
            },
        )

    def _uncovered(self, ctx, detection, phases, handled) -> None:
        groups: dict[str, list[str]] = {}
        for decl in phases:
            name = decl.get("name")
            if name in handled:
                continue

            for ancestor in self._kind_ancestors(ctx, name):
                groups.setdefault(ancestor, []).append(name)

        # Quando há mais de um ancestral kind comum, mantém o grupo mais
        # específico para evitar diagnósticos e sugestões duplicadas.
        candidates = {
            general: list(dict.fromkeys(names))
            for general, names in groups.items()
            if len(set(names)) >= 2
        }
        selected: dict[str, list[str]] = {}
        for general, names in candidates.items():
            more_specific_common = any(
                general in self._ancestors(ctx, other)
                and set(names) <= set(other_names)
                for other, other_names in candidates.items()
                if other != general
            )
            if not more_specific_common:
                selected[general] = names

        grouped_names = {
            name for names in selected.values() for name in names
        }
        for general, names in selected.items():
            specifics = list(dict.fromkeys(names))
            lines = ctx.lines_for(general, *specifics)
            line = lines[0] if lines else None
            gname = f"{general}_Phases"
            text = (
                f"disjoint complete genset {gname} {{\n"
                f"    general {general}\n"
                f"    specifics {', '.join(specifics)}\n}}"
            )
            detection.coercions.append(coerce(
                "ODP_PHASE_SEM_GENSET", line,
                f"As phases {', '.join(specifics)} de {general} não têm genset.",
                f"Acrescente:\n{text}",
                fix={"op": "append", "text": text},
            ))
            detection.patterns.append(PatternMatch(
                pattern=PATTERN,
                status=STATUS_INCOMPLETO,
                lines=lines,
                participants={"general": general, "specifics": specifics, "genset": None},
            ))

        # Uma phase com ancestral kind, mas sem irmã, é incompleta e não inválida.
        for decl in phases:
            name = decl.get("name")
            if name in handled or name in grouped_names:
                continue
            kind_ancestors = self._kind_ancestors(ctx, name)
            if not kind_ancestors:
                continue
            general = kind_ancestors[0]
            line = decl.get("line") or ctx.line_of(name)
            detection.coercions.append(coerce(
                "ODP_PHASE_SEM_IRMA", line,
                f"A phase {name} possui ancestral kind {general}, mas não tem phase irmã.",
                f"Declare outra phase com ancestral comum {general} e agrupe-as em um genset disjoint.",
            ))
            detection.patterns.append(PatternMatch(
                pattern=PATTERN,
                status=STATUS_INCOMPLETO,
                lines=ctx.lines_for(name, general),
                participants={"general": general, "specifics": [name], "genset": None},
            ))
