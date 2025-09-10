// RoomZone.cs
using UnityEngine;

[RequireComponent(typeof(Collider))]
public class RoomZone : MonoBehaviour
{
    [Header("표시할 방 이름")]
    public string roomName = "거실";
    [Tooltip("겹칠 때 값이 큰 존이 승리")]
    public int priority = 0;

    void Reset()
    {
        var c = GetComponent<Collider>();
        c.isTrigger = true;
    }
}
