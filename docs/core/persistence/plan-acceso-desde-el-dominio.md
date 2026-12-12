# Propuesta de acceso al repositorio desde el dominio

**Estado implementado.** La [especificación de uso](model-repositories.md) documenta el registro, los mixins y el alcance que activa los repositorios.

## Qué se quiere mejorar

Una regla de negocio debería tener un dueño al que se le pueda pedir que actúe. Si tres Features cargan los mismos apuntes, verifican su elegibilidad y calculan el saldo por conciliar, el primer cambio es dar ese comportamiento a un objeto de dominio. El segundo cambio, independiente, es permitir que el propio dominio encuentre los apuntes cuando seleccionarlos forma parte de la regla. Sólo este último requiere acceso a un repositorio.

El control para evaluar la propuesta es un dominio rico con repositorio explícito. El ejemplo de conciliación muestra dos llamadas que comparten una sola implementación de la regla.

```python
# La aplicación ya tiene los apuntes, por ejemplo tras una lectura por lote.
plan = Conciliacion.planear(apuntes, politica)

# Seleccionar los apuntes por identidad forma parte de esta operación de dominio.
plan = Conciliacion.planear_por_ids(ids, politica)
```

En la segunda variante, el método llama a `Apunte.browse(ids)`, comprueba que obtuvo todas las identidades requeridas y delega en `planear`. Ambas devuelven un plan de dominio. La Feature conserva autorización, transacción, coordinación externa y conversión al DTO de salida. Conciliación sirve para probar el diseño. Una tarifa que ya tiene sus tramos puede calcular su importe sin adoptar el mixin.

## Superficie pública propuesta

| Operación | Contrato |
| --- | --- |
| `Modelo.get(id)` | Método de clase. Devuelve el modelo o `None` si está ausente o fuera del alcance de lectura. Los errores del proveedor se propagan con una causa distinguible. |
| `Modelo.browse(ids)` | Método de clase. Devuelve en lote los registros existentes y visibles. La operación de dominio que requiere el conjunto completo verifica las identidades. |
| `Modelo.search(criteria)` | Método de clase. Devuelve una página de `EntityCollection[Modelo]` con la semántica del repositorio actual. Un cálculo sobre todos los resultados requiere una consulta que lo garantice. |
| `Modelo.repository` | Vista activa que conserva los métodos del repositorio concreto, incluidas las consultas con nombre. |
| `instancia.save()` | Capacidad de `RepositoryWritable`. Delega en el mismo `save` del repositorio y participa en la unidad activa. La decisión de confirmar corresponde al dueño de la unidad. |
| Preguntas propias del negocio | Un método de dominio puede usar los accesos anteriores. Para consultas complejas o repetidas, un repositorio tipado puede ofrecer un método como `apuntes_con_saldo(cuenta, fecha)`. |

`RepositoryReadable` habilita la lectura. `RepositoryWritable` incorpora `save` para raíces que lo requieren. Los métodos de consulta son `classmethod` para resolver el tipo concreto y conservar el tipo de retorno. La construcción ordinaria y las fábricas de negocio producen objetos en memoria. Los cambios se expresan mediante métodos como `aplicar_descuento`.

## Composición y duración

1. **Al construir el bounded context**, registrar explícitamente el tipo de dominio, su proveedor y sus capacidades. Usar el contenedor de Dependency Injector que ya compone el framework. Una asociación ambigua para el mismo tipo dentro del mismo contexto debe fallar al construirlo. Un proveedor SQL puede usar el mapeo existente. Un proveedor de lectura por API puede devolver tipos locales mediante su adaptador.
2. **Al entrar en la operación**, activar los proveedores de ese contexto. Para SQL, vincular el repositorio exacto que entrega la unidad de trabajo, con los filtros, permisos y modo de escritura de la ejecución. El código ya ofrece `AggregateRepository.bound_to(unit)` para reenlazar una vista tipada. Una operación exclusivamente remota puede activar un lector sin abrir SQL.
3. **Al invocar el método de clase**, resolver únicamente el acceso declarado para ese tipo. El coste del diseño es una dependencia ambiental. Se hace visible mediante el mixin, un bloque de activación y un error identificable al usarlo sin alcance activo. Resolver o guardar servicios en una variable mutable de la clase mezclaría ejecuciones y tenants.
4. **Al salir**, invalidar el vínculo incluso si otro trabajo copió el contexto. Los bloques anidados restauran el vínculo anterior. Un trabajo concurrente abre su propia unidad. La unidad y el vínculo comprueban el hilo, la tarea y el fin de vida.

Ejemplo de composición propuesto para SQL. El repositorio recibido aquí es el autorizado para la operación.

```python
with repositorio.context() as unidad:
    with modelos.activate(unidad):
        plan = Conciliacion.planear_por_ids(ids, politica)
        # El caso de uso decide si aplica el plan o sólo lo presenta.
```

Un clic de usuario, un job y un test pueden abrir el mismo tipo de alcance. En operaciones SQL, la aplicación es dueña de abrir y cerrar la unidad. Si un método necesita cargar algo después de salir, el llamador puede precargar la relación o abrir deliberadamente otra operación y releer por identidad. Una sesión nueva puede ver otros datos y no puede recuperar los bloqueos de la anterior. El acceso mediante el mixin debe conservar las mismas restricciones que el repositorio explícito, también al navegar relaciones. [Unidad de trabajo](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/workflows/unit_of_work.py) · [Ciclo de vida de Session en SQLAlchemy](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)

## Qué corresponde a cada capa

| Situación | Decisión |
| --- | --- |
| Una regla usa valores o hijos que ya tiene | Ejecutarla en la entidad, la raíz, una colección o una política de dominio. Una vez cargados los datos, debe poder probarse sin contenedor. |
| La regla necesita otro agregado del mismo contexto | Puede importar su tipo y consultarlo. Si ambas raíces deben cambiar juntas, explicitar qué operación coordina las escrituras y qué garantía de concurrencia exige. El mapeo de una relación por sí solo no concede propiedad. |
| La regla depende de una estrategia intercambiable | Componer un puerto pequeño con vocabulario de negocio, por ejemplo una política de imputación. La composición puede elegir la implementación. |
| El dueño de la operación es otro bounded context | Definir un puerto local que represente lo que se pide al otro servicio. La integración traduce tipos y errores. Si el libro oficial está en Odoo, su servicio ejecuta la conciliación definitiva y devuelve el resultado. |
| Contexto de ejecución | Usar `use_context()` para información ambiental, como actor o correlación. Si cambiar un dato cambia el importe o la elegibilidad, expresarlo como entrada o política de dominio. La autorización real reside en el proveedor vinculado. |
| Eventos | La entidad registra un hecho con `record()`. Las invariantes se verifican antes de completar la operación. Las suscripciones viven en handlers y los efectos externos siguen la política de publicación de la aplicación. `after_commit` permite notificar tras confirmar; si se requiere entrega recuperable ante caída del proceso, evaluar un outbox transaccional por separado. |
| Features, respuestas y adaptadores | El dominio trabaja con entidades, valores, políticas, errores propios, colecciones y `Criteria`. La Feature llama al dominio, traduce el resultado y usa el bus cuando necesita orquestar. Los detalles de SQL, HTTP y sus DTO pertenecen al adaptador. |

## Orden de entrega y decisión de adopción

1. **Extraer una regla real.** Elegir una operación pequeña que hoy obligue a la aplicación a conocer reglas internas. Escribirla sobre datos cargados y verificar casos completos, parciales e inválidos. Registrar qué decisiones salieron de la Feature. Esta fase aporta valor por sí sola.
2. **Añadir lectura por clase.** Implementar el mixin, la asociación de proveedores por contexto y el alcance de ejecución. Probar paridad con el acceso explícito en memoria y SQL y con un lector remoto simulado. Cubrir tipos sin proveedor, IDs ausentes, errores de red, alcance por tenant, sólo lectura, anidamiento y ejecución concurrente. Un adaptador que no pueda respetar un filtro o una capacidad solicitada debe devolver un error explícito.
3. **Medir con relaciones reales.** Ejecutar la misma regla con datos precargados, con navegación diferida dentro de la unidad y mediante lectura por lote. Contar consultas SQL o peticiones al proveedor al aumentar el número de apuntes. Incluir una relación mayor que el límite de detalle anidado de 40. Para cada variante comprobar el resultado completo y el comportamiento tras cerrar la unidad. [Contrato de relaciones y paginación](../../../sincpro_framework/ddd/entity/relations.py)
4. **Pilotar escritura sólo si hay un beneficio adicional.** Comparar `unidad.save(raiz)` e `instancia.save()` con altas y modificaciones. Exigir igualdad en hooks, control de versión, alcance, sólo lectura y rollback. Dos intentos de aplicar la misma conciliación contra un saldo ya consumido deben comportarse igual por ambas vías. Un efecto remoto requiere garantías de la API propietaria; el rollback SQL únicamente cubre la transacción local.

**Criterio de adopción.** Mantener la variante de acceso por clase allí donde el modelo encapsula una selección del negocio que sus llamadores tendrían que repetir, conserva los límites de acceso y la cantidad de consultas por lote es aceptable y conocida. Si la única diferencia observada es ahorrar el argumento `repositorio`, conservar la regla extraída y el repositorio explícito. Evaluar lectura y escritura por separado.

El piloto usa la contabilización del ledger. `Entry.post_by_id` localiza el asiento y llama al mismo método `post` que se usa con un asiento cargado. La Feature guarda el asiento y mantiene la publicación en aplicación. Las pruebas comparan la carga diferida y la precarga por lote con más de 40 apuntes, y verifican por separado la publicación configurada en el repositorio tras el commit.

### Puntos de extensión existentes

- [Vista tipada y semántica de get, search, browse y save](../../../sincpro_framework/ddd/repositories/aggregate_repository.py)
- [Contenedor actual](../../../sincpro_framework/ioc.py) y [unidad SQL activa](../../../sincpro_framework/data_layer/orm/sqlalchemy/infrastructure/unit_in_play.py)
- [Registro de eventos en Entity](../../../sincpro_framework/ddd/entity/entity.py) y [contexto de ejecución](../../../sincpro_framework/context/entrypoint/facade.py)
- [Pruebas de restricciones del repositorio](../../../tests/data_layer/orm/test_scoped_repository.py)
