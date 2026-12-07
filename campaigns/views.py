import traceback
from datetime import date, timedelta
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions
from django.db import transaction
from django.db.models import Sum, Q
from django.utils import timezone
from .models import Campaign, TargetByTeam, LevelConfig
from sales.models import Sale

CAMPAIGN_DURATION_DAYS = 21


def ensure_current_campaign(today: date) -> Campaign | None:
    """
    Si la campaña activa ya llegó o pasó su fecha de cierre (cada 21 días),
    la cierra automáticamente y crea/activa las siguientes campañas de 21 días
    hasta alcanzar la fecha de hoy, copiando metas por equipo.
    """
    campaign = Campaign.objects.filter(is_active=True).order_by('-start_date').first()
    if not campaign:
        campaign = Campaign.objects.order_by('-start_date').first()
        if not campaign:
            return None
        campaign.is_active = True
        campaign.save(update_fields=['is_active'])

    # Avanza en ciclos de 21 días mientras today >= campaign.end_date
    # (ej. Campaña 16: 11 nov -> 2 dic; el 2 dic inicia la Campaña 17: 2 dic -> 23 dic)
    while campaign.end_date and today >= campaign.end_date:
        with transaction.atomic():
            prev_campaign = campaign
            prev_campaign.is_active = False
            prev_campaign.save(update_fields=['is_active'])

            try:
                next_num = int(str(prev_campaign.code).strip()) + 1
            except ValueError:
                next_num = Campaign.objects.count() + 1

            next_code = str(next_num)
            next_start = prev_campaign.end_date
            next_end = next_start + timedelta(days=CAMPAIGN_DURATION_DAYS)

            campaign, created = Campaign.objects.get_or_create(
                code=next_code,
                defaults={
                    'name': f'Campaña {next_code}',
                    'start_date': next_start,
                    'end_date': next_end,
                    'global_target': prev_campaign.global_target,
                    'is_active': True,
                },
            )

            if not created:
                campaign.start_date = next_start
                campaign.end_date = next_end
                campaign.is_active = True
                campaign.save(update_fields=['start_date', 'end_date', 'is_active'])

            # Copiar metas por equipo de la campaña anterior si la nueva aún no tiene
            if not campaign.team_targets.exists():
                prev_targets = TargetByTeam.objects.filter(campaign=prev_campaign)
                TargetByTeam.objects.bulk_create([
                    TargetByTeam(
                        campaign=campaign,
                        coordinator=t.coordinator,
                        target_orders=t.target_orders,
                        target_amount=t.target_amount,
                    )
                    for t in prev_targets
                ])

    return campaign


class ActiveCampaignProjectionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            today = timezone.localdate()
            campaign = ensure_current_campaign(today)

            if not campaign:
                return Response({"message": "No hay ninguna campaña base programada."}, status=404)

            start_date = campaign.start_date or today
            end_date = campaign.end_date or (start_date + timedelta(days=CAMPAIGN_DURATION_DAYS))
            total_days = max(1, (end_date - start_date).days)
            current_day = max(1, min((today - start_date).days + 1, total_days))

            sales_in_campaign = Sale.objects.filter(
                created_at__date__gte=start_date,
                created_at__date__lt=end_date,
            ).exclude(status=Sale.Status.CANCELADO)

            total_real_sales = sales_in_campaign.aggregate(total=Sum('total_amount'))['total'] or 0
            total_real_orders = sales_in_campaign.count()

            global_target = float(campaign.global_target) if campaign.global_target else 0
            progress_percentage = (
                min(round((float(total_real_sales) / global_target) * 100, 1), 100)
                if global_target > 0
                else 0
            )

            team_targets = TargetByTeam.objects.filter(campaign=campaign).select_related('coordinator')
            teams_progress = []
            levels = LevelConfig.objects.all().order_by('required_orders')

            for item in team_targets:
                coord = item.coordinator
                vendedoras_ids = (
                    coord.vendedoras_a_cargo.values_list('id', flat=True)
                    if hasattr(coord, 'vendedoras_a_cargo')
                    else []
                )

                coord_sales_qs = sales_in_campaign.filter(
                    Q(seller=coord) | Q(seller_id__in=vendedoras_ids)
                )

                coord_sales = coord_sales_qs.aggregate(total=Sum('total_amount'))['total'] or 0
                coord_orders = coord_sales_qs.count()

                team_pct = (
                    min(round((float(coord_sales) / float(item.target_amount)) * 100, 1), 100)
                    if item.target_amount > 0
                    else 0
                )

                current_level = "Sin Nivel"
                est_cash = 0
                est_product = 0

                for lvl in levels:
                    if coord_orders >= lvl.required_orders:
                        current_level = lvl.get_name_display()
                        est_cash = float(lvl.cash_bonus)
                        est_product = float(lvl.free_product_bonus)

                teams_progress.append({
                    "coordinator_id": coord.id,
                    "coordinator_name": getattr(coord, 'full_name', str(coord)),
                    "target_amount": float(item.target_amount),
                    "achieved_amount": float(coord_sales),
                    "target_orders": item.target_orders,
                    "achieved_orders": coord_orders,
                    "percentage": team_pct,
                    "current_level": current_level,
                    "estimated_cash_bonus": est_cash,
                    "estimated_free_product": est_product,
                })

            return Response({
                "campaign": {
                    "id": campaign.id,
                    "code": campaign.code,
                    "name": campaign.name,
                    "start_date": campaign.start_date,
                    "end_date": campaign.end_date,
                    "global_target": global_target,
                    "total_real_sales": float(total_real_sales),
                    "total_real_orders": total_real_orders,
                    "progress_percentage": progress_percentage,
                    "current_day": current_day,
                    "total_days": total_days,
                    "goal_orders": 30,
                    "current_orders": total_real_orders,
                    "new_clients_pct": 50,
                    "reactivations_pct": 30,
                    "resort_pct": 20,
                },
                "teams_progress": teams_progress,
            })
        except Exception as e:
            error_trace = traceback.format_exc()
            print("--- ERROR 500 DETALLADO ---")
            print(error_trace)
            return Response({"error": str(e), "trace": error_trace}, status=500)