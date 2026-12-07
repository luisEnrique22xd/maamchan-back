from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from django.db import transaction
from django.db.models import Q

from .models import Category, Product, Sale, Payment
from .serializers import CategorySerializer, ProductSerializer, SaleSerializer, PaymentSerializer


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [permissions.IsAuthenticated]


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        inventory_type = self.request.query_params.get('inventory_type')

        # Si el frontend envía ?inventory_type=CEDIS o INTERNO, filtramos aquí
        if inventory_type:
            queryset = queryset.filter(inventory_type=inventory_type)

        return queryset

# class SaleViewSet(viewsets.ModelViewSet):
#     queryset = Sale.objects.all()
#     serializer_class = SaleSerializer
#     permission_classes = [permissions.IsAuthenticated]
    
#     def get_queryset(self):
#         user = self.request.user

#         # 0. FILTRADO JERÁRQUICO POR RED DE VENTAS
#         if user.is_superuser or user.role_primary == 'DIRECTORA':
#             # La Directora ve absolutamente todas las ventas de la red
#             queryset = Sale.objects.select_related('seller', 'seller__coordinadora').all()
#         elif user.role_primary == 'COORDINADORA':
#             # La Coordinadora ve sus propias ventas + las de sus vendedoras a cargo
#             equipo_ids = user.vendedoras_a_cargo.values_list('id', flat=True)
#             queryset = Sale.objects.filter(
#                 Q(seller=user) | Q(seller_id__in=equipo_ids)
#             ).select_related('seller', 'seller__coordinadora')
#         else:
#             # La Vendedora común solo ve sus propias ventas
#             queryset = Sale.objects.filter(seller=user).select_related('seller', 'seller__coordinadora')

#         # 1. Filtro por estado (PENDIENTE, PAGADO, CANCELADO)
#         status_param = self.request.query_params.get('status')
#         if status_param:
#             queryset = queryset.filter(status=status_param.upper())

#         # 2. Filtro por tipo de venta (CONTADO, CREDITO, ANTICIPO)
#         sale_type = self.request.query_params.get('sale_type')
#         if sale_type:
#             queryset = queryset.filter(sale_type=sale_type.upper())

#         # 3. Búsqueda por nombre de cliente (búsqueda parcial insensible a mayúsculas)
#         customer = self.request.query_params.get('customer')
#         if customer:
#             queryset = queryset.filter(customer_name__icontains=customer)

#         # 4. Rango de fechas (formato: YYYY-MM-DD)
#         start_date = self.request.query_params.get('start_date')
#         end_date = self.request.query_params.get('end_date')
#         if start_date:
#             queryset = queryset.filter(created_at__date__gte=start_date)
#         if end_date:
#             queryset = queryset.filter(created_at__date__lte=end_date)

#         return queryset.order_by('-created_at')

#     def perform_create(self, serializer):
#         serializer.save(seller=self.request.user)
from django.db.models import Count, Q, Sum
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response


class SaleViewSet(viewsets.ModelViewSet):
    queryset = Sale.objects.all()
    serializer_class = SaleSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user

        # 0. FILTRADO JERÁRQUICO POR RED DE VENTAS
        if user.is_superuser or user.role_primary == 'DIRECTORA':
            queryset = Sale.objects.select_related('seller', 'seller__coordinadora').all()
        elif user.role_primary == 'COORDINADORA':
            equipo_ids = user.vendedoras_a_cargo.values_list('id', flat=True)
            queryset = Sale.objects.filter(
                Q(seller=user) | Q(seller_id__in=equipo_ids)
            ).select_related('seller', 'seller__coordinadora')
        else:
            queryset = Sale.objects.filter(seller=user).select_related('seller', 'seller__coordinadora')

        # 1. Filtro por estado (PENDIENTE, PAGADO, CANCELADO)
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param.upper())

        # 2. Filtro por tipo de venta (CONTADO, CREDITO, ANTICIPO)
        sale_type = self.request.query_params.get('sale_type')
        if sale_type:
            queryset = queryset.filter(sale_type=sale_type.upper())

        # 3. Búsqueda por nombre de cliente
        customer = self.request.query_params.get('customer')
        if customer:
            queryset = queryset.filter(customer_name__icontains=customer)

        # 4. Rango de fechas (formato: YYYY-MM-DD)
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(created_at__date__gte=start_date)
        if end_date:
            queryset = queryset.filter(created_at__date__lte=end_date)

        return queryset.order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(seller=self.request.user)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        sale = self.get_object()

        if sale.status == 'CANCELADO':
            return Response(
                {'detail': 'La venta ya está cancelada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        sale.status = 'CANCELADO'
        sale.save(update_fields=['status'])

        return Response(
            {
                'detail': 'Venta cancelada correctamente.',
                'id': sale.id,
                'status': sale.status,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['get'], url_path='zone-report')
    def zone_report(self, request):
        # Si tu modelo Sale tiene campo 'zone', agrúpalas excluyendo canceladas
        qs = self.get_queryset().exclude(status='CANCELADO')
        if not hasattr(Sale, 'zone'):
            return Response({'zones': []}, status=status.HTTP_200_OK)

        grouped = (
            qs.exclude(zone__isnull=True)
            .exclude(zone='')
            .values('zone')
            .annotate(
                total_sales=Count('id'),
                total_revenue=Sum('total_amount'),
            )
            .order_by('-total_revenue')
        )

        zones = [
            {
                'zone': row['zone'],
                'total_sales': row['total_sales'],
                'total_revenue': float(row['total_revenue'] or 0),
            }
            for row in grouped
        ]
        return Response({'zones': zones}, status=status.HTTP_200_OK)


class PaymentViewSet(viewsets.ModelViewSet):
    queryset = Payment.objects.all()
    serializer_class = PaymentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        sale_id = request.data.get('sale')
        amount = request.data.get('amount')

        if not sale_id or not amount:
            return Response(
                {"error": "Se requiere el ID de la venta ('sale') y el monto ('amount')."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            sale = Sale.objects.get(id=sale_id)
        except Sale.DoesNotExist:
            return Response({"error": "La venta especificada no existe."}, status=status.HTTP_404_NOT_FOUND)

        if sale.status == Sale.Status.PAGADO:
            return Response({"error": "Esta venta ya se encuentra pagada completamente."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            response = super().create(request, *args, **kwargs)
            sale.refresh_from_db()

        return response
    
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions
from django.db.models import Sum, Count, Q
from django.utils import timezone
from sales.models import Sale
from users.models import CustomUser

class DashboardSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        now = timezone.now()

        # Base QuerySet según la jerarquía del usuario
        if user.is_superuser or user.role_primary == 'DIRECTORA':
            sales_qs = Sale.objects.all()
            sellers_qs = CustomUser.objects.filter(role_primary='VENDEDORA', is_active=True)
        elif user.role_primary == 'COORDINADORA':
            equipo_ids = user.vendedoras_a_cargo.values_list('id', flat=True)
            sales_qs = Sale.objects.filter(Q(seller=user) | Q(seller_id__in=equipo_ids))
            sellers_qs = user.vendedoras_a_cargo.filter(is_active=True)
        else:
            sales_qs = Sale.objects.filter(seller=user)
            sellers_qs = CustomUser.objects.filter(id=user.id)

        # 1. Ventas del Mes
        sales_this_month = sales_qs.filter(
            created_at__year=now.year,
            created_at__month=now.month
        ).aggregate(total=Sum('total_amount'))['total'] or 0

        # 2. Cuentas por Cobrar (Saldos pendientes en ventas no pagadas)
        accounts_receivable = sales_qs.filter(
            status=Sale.Status.PENDIENTE
        ).aggregate(
            total_balance=Sum('balance_due'),
            count=Count('id')
        )

        # 3. Expedientes por Validar
        pending_expedientes = CustomUser.objects.filter(
            is_active=False 
        ).count()

        # 4. Vendedoras Activas
        active_sellers = sellers_qs.count()

        # 5. Top 5 Líderes de Ventas
        top_sellers_data = sales_qs.filter(
            created_at__year=now.year,
            created_at__month=now.month
        ).values('seller__first_name', 'seller__last_name_paternal', 'seller__coordinadora__first_name')\
         .annotate(total_sales=Sum('total_amount'))\
         .order_by('-total_sales')[:5]

        top_sellers = [
            {
                "name": f"{item['seller__first_name']} {item['seller__last_name_paternal'] or ''}".strip(),
                "team": item['seller__coordinadora__first_name'] or "Directa",
                "sales": f"${item['total_sales']:,.2f}"
            }
            for item in top_sellers_data
        ]

        return Response({
            "user": {
                "first_name": user.first_name,
                "role_display": user.get_role_primary_display(),
            },
            "kpis": {
                "monthly_sales": f"${sales_this_month:,.2f}",
                "accounts_receivable_total": f"${accounts_receivable['total_balance'] or 0:,.2f}",
                "accounts_receivable_count": f"{accounts_receivable['count']} cuentas",
                "pending_expedientes": pending_expedientes,
                "active_sellers": active_sellers,
            },
            "top_sellers": top_sellers
        })
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.db.models import Sum
from django.utils.dateparse import parse_date
from rest_framework.decorators import action
from rest_framework.response import Response
from .models import Product, SaleItem, Sale

def money(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

@action(detail=False, methods=["get"], url_path="campaign-report")
def campaign_report(self, request):
    start_str = request.query_params.get("start_date")
    start_date = parse_date(start_str) if start_str else datetime.now().date()
    end_date = start_date + timedelta(days=20)  # Campaña de 21 días
    inventory_type = request.query_params.get("inventory_type")  # 'INTERNO' o 'CEDIS'

    qs = Product.objects.filter(is_active=True).select_related("category")
    if inventory_type in ("INTERNO", "CEDIS"):
        qs = qs.filter(inventory_type=inventory_type)

    # Apartados: unidades en ventas PENDIENTES dentro de los 21 días de campaña
    reserved_map = dict(
        SaleItem.objects.filter(
            sale__status=Sale.Status.PENDIENTE,
            sale__created_at__date__gte=start_date,
            sale__created_at__date__lte=end_date,
        )
        .values("product_id")
        .annotate(total_reserved=Sum("quantity"))
        .values_list("product_id", "total_reserved")
    )

    rows = []
    totales = {
        "existencia": 0,
        "apartados": 0,
        "disponibles": 0,
        "valor_inventario_catalogo": Decimal("0.00"),
        "valor_inventario_vendedora": Decimal("0.00"),
    }

    for p in qs.order_by("code"):
        existencia = int(p.stock or 0)
        apartados = max(0, int(reserved_map.get(p.id, 0) or 0))
        disponibles = max(0, existencia - apartados)

        valor_catalogo = money(Decimal(str(p.public_price or "0.00")))
        valor_vendedora = money(valor_catalogo * Decimal("0.70"))

        rows.append({
            "clave": p.code,
            "descripcion": p.name,
            "existencia": existencia,
            "apartados": apartados,
            "disponibles": disponibles,
            "valor_catalogo": f"{valor_catalogo:.2f}",
            "valor_vendedora": f"{valor_vendedora:.2f}",
        })

        totales["existencia"] += existencia
        totales["apartados"] += apartados
        totales["disponibles"] += disponibles
        totales["valor_inventario_catalogo"] += money(Decimal(disponibles) * valor_catalogo)
        totales["valor_inventario_vendedora"] += money(Decimal(disponibles) * valor_vendedora)

    return Response({
        "campaign_days": 21,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "inventory_type": inventory_type or "TODOS",
        "items": rows,
        "totals": {
            "existencia": totales["existencia"],
            "apartados": totales["apartados"],
            "disponibles": totales["disponibles"],
            "valor_inventario_catalogo": f"{money(totales['valor_inventario_catalogo']):.2f}",
            "valor_inventario_vendedora": f"{money(totales['valor_inventario_vendedora']):.2f}",
        },
    })        
    
from django.db.models import Count, Sum
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from .models import Sale
from .serializers import SaleSerializer

TLAXCALA_ZONE_COORDS = {
    "Tlaxcala": (19.3139, -98.2378),
    "Apizaco": (19.4136, -98.1419),
    "Huamantla": (19.3156, -97.9258),
    "Chiautempan": (19.3186, -98.1942),
    "San José Xicohténcatl": (19.3025, -98.2330),
    "Calpulalpan": (19.5917, -98.5694),
    "Zacatelco": (19.2167, -98.2417),
}


class SaleViewSet(viewsets.ModelViewSet):
    queryset = Sale.objects.all()
    serializer_class = SaleSerializer

    @action(detail=False, methods=["get"], url_path="zone-report")
    def zone_report(self, request):
        qs = Sale.objects.exclude(status=Sale.Status.CANCELADO)

        grouped = (
            qs.values("zone")
            .annotate(
                total_sales=Count("id"),
                total_revenue=Sum("total_amount"),
            )
            .order_by("-total_revenue")
        )

        zones = []
        for row in grouped:
            zone_name = (row.get("zone") or "Tlaxcala").strip()
            lat, lng = TLAXCALA_ZONE_COORDS.get(zone_name, (19.3182, -98.2375))
            zones.append({
                "zone": zone_name,
                "lat": lat,
                "lng": lng,
                "total_sales": row["total_sales"],
                "total_revenue": float(row["total_revenue"] or 0),
            })

        return Response({"zones": zones})